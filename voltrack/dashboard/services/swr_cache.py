"""
Cache helper for slow upstream calls: serve the last answer at once, refresh it once in the background.

Why it exists: the Live Fleet Alerts page polls slow upstream APIs (5-40 s). With a plain
"cache for 60 s, then fetch again" every poll found a cold cache, so every poll made a user wait,
tied up one of the few gunicorn threads, and when several polls arrived together each of them
fetched upstream again.

How ``cached_fetch`` behaves
  fresh      The cached value is younger than ``fresh_ttl``: return it. No upstream call.
  stale      Older than ``fresh_ttl`` but younger than ``max_stale``: return it AT ONCE and start ONE
             background refresh (a lock stops every other request from starting another).
  cold       Nothing cached, or older than ``max_stale``: fetch now. Only one request fetches; the
             others wait for its result instead of each calling upstream.
  failure    If a fetch fails and an older value exists, that value is returned. Only when there is
             nothing at all does the error reach the caller.

``begin_tracking()`` / the returned list tell a view whether any value it used was stale, so the page
can ask again a few seconds later and pick up the refreshed data.
"""
import contextvars
import logging
import threading
import time

from django.core.cache import cache

logger = logging.getLogger(__name__)

_stale_box = contextvars.ContextVar("swr_cache_stale_box", default=None)


def begin_tracking():
    """Start recording stale answers for the current request. Returns a list that gains an item
    each time a stale value is served; an empty list means every value was fresh."""
    box = []
    _stale_box.set(box)
    return box


def _note_stale():
    box = _stale_box.get()
    if box is not None:
        box.append(True)


def _try_lock(key, ttl):
    """Take a lock that expires by itself. True when this caller now holds it. If the cache cannot
    be reached we cannot coordinate, so the caller proceeds as if it holds the lock."""
    try:
        return bool(cache.add(key, 1, ttl))
    except Exception as exc:
        logger.warning("swr_cache: could not take lock %s (%s); continuing without it", key, exc)
        return True


def _release(key):
    try:
        cache.delete(key)
    except Exception:
        pass


def _spawn(fn):
    """Run ``fn`` on a background thread. Separate function so tests can run it inline."""
    threading.Thread(target=fn, daemon=True, name="swr-refresh").start()


def _store(key, value, stale_ttl):
    cache.set(key, {"v": value, "at": time.time()}, stale_ttl)


def cached_fetch(key, fetch, *, fresh_ttl, stale_ttl, max_stale=None, lock_ttl=60, wait=25):
    """
    Return ``fetch()`` through the cache described in the module docstring.

    key        cache key (the value is stored under it with a timestamp)
    fetch      zero-argument callable that calls upstream and returns the value; may raise
    fresh_ttl  seconds a value counts as current
    stale_ttl  seconds the value is kept at all, for serving stale and for falling back on failure
    max_stale  oldest age (seconds) that may still be served stale. Default: ``stale_ttl``.
    lock_ttl   seconds before a refresh lock expires on its own (set above the upstream timeout)
    wait       longest a request waits for another request's cold fetch before fetching itself
    """
    max_stale = stale_ttl if max_stale is None else max_stale
    lock_key = f"{key}:refreshing"
    entry = cache.get(key)
    now = time.time()

    if entry is not None:
        age = now - entry["at"]
        if age < fresh_ttl:
            return entry["v"]
        if age < max_stale:
            _refresh_in_background(key, lock_key, fetch, stale_ttl, lock_ttl)
            _note_stale()
            return entry["v"]

    return _fetch_now(key, lock_key, fetch, stale_ttl, lock_ttl, wait, fallback=entry)


def _refresh_in_background(key, lock_key, fetch, stale_ttl, lock_ttl):
    if not _try_lock(lock_key, lock_ttl):
        return  # someone is already refreshing it

    def run():
        try:
            _store(key, fetch(), stale_ttl)
        except Exception as exc:
            logger.warning("swr_cache: background refresh of %s failed: %s", key, exc)
        finally:
            _release(lock_key)

    _spawn(run)


def _fetch_now(key, lock_key, fetch, stale_ttl, lock_ttl, wait, fallback):
    if _try_lock(lock_key, lock_ttl):
        try:
            value = fetch()
            _store(key, value, stale_ttl)
            return value
        except Exception:
            if fallback is not None:
                logger.warning("swr_cache: fetch of %s failed; serving the older value", key)
                _note_stale()
                return fallback["v"]
            raise
        finally:
            _release(lock_key)

    # Another request is already fetching: wait for its result rather than calling upstream again.
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.25)
        entry = cache.get(key)
        if entry is not None and (fallback is None or entry["at"] > fallback["at"]):
            return entry["v"]
        if cache.get(lock_key) is None:
            break  # the other fetch ended without storing anything (it failed)
    if fallback is not None:
        _note_stale()
        return fallback["v"]
    value = fetch()  # the other fetch failed or timed out: try for ourselves
    _store(key, value, stale_ttl)
    return value
