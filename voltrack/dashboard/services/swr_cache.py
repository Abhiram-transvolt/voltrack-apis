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
import uuid

from django.core.cache import cache

logger = logging.getLogger(__name__)

_stale_box = contextvars.ContextVar("swr_cache_stale_box", default=None)


class UpstreamBusy(Exception):
    """Another request is fetching this value and it did not arrive in time, and there is no older
    value to show. The caller should answer "not available yet" and let the page ask again, rather
    than start a second upstream call."""


def begin_tracking():
    """Start recording stale answers for the current request. Returns a list that gains the age in
    seconds of each stale value served; an empty list means every value was fresh."""
    box = []
    _stale_box.set(box)
    return box


def end_tracking():
    """Stop recording. Call in a ``finally`` after ``begin_tracking()``: gthread workers reuse the same
    thread for the next request, and a box left behind would collect that request's stale answers."""
    _stale_box.set(None)


def _note_stale(age=0.0):
    box = _stale_box.get()
    if box is not None:
        box.append(max(0.0, age))


def note_stale():
    """For callers that turn UpstreamBusy into an empty answer: still tell the page to ask again."""
    _note_stale()


def _cache_get(key):
    """cache.get that treats an unreachable cache as a miss (the app must work without Redis)."""
    try:
        return cache.get(key)
    except Exception as exc:
        logger.warning("swr_cache: cache read of %s failed (%s)", key, exc)
        return None


def _try_lock(key, ttl):
    """Take a lock that expires by itself. Returns the owner token, or None if someone else holds it.
    If the cache cannot be reached we cannot coordinate, so the caller proceeds as if it holds the lock."""
    token = uuid.uuid4().hex
    try:
        return token if cache.add(key, token, ttl) else None
    except Exception as exc:
        logger.warning("swr_cache: could not take lock %s (%s); continuing without it", key, exc)
        return token


def _release(key, token):
    """Delete the lock only if it is still ours. A lock that expired and was taken by another
    request must not be deleted by the first one."""
    try:
        if cache.get(key) == token:
            cache.delete(key)
    except Exception:
        pass


def _spawn(fn):
    """Run ``fn`` on a background thread. Separate function so tests can run it inline."""
    threading.Thread(target=fn, daemon=True, name="swr-refresh").start()


def _store(key, value, stale_ttl):
    """Save the value. A failed save (cache down) must never throw away a successful fetch."""
    try:
        cache.set(key, {"v": value, "at": time.time()}, stale_ttl)
    except Exception as exc:
        logger.warning("swr_cache: could not store %s (%s)", key, exc)


def cached_fetch(key, fetch, *, fresh_ttl, stale_ttl, max_stale=None, lock_ttl=60, wait=25):
    """
    Return ``fetch()`` through the cache described in the module docstring.

    key        cache key (the value is stored under it with a timestamp)
    fetch      zero-argument callable that calls upstream and returns the value; may raise
    fresh_ttl  seconds a value counts as current
    stale_ttl  seconds the value is kept at all, for serving stale and for falling back on failure
    max_stale  oldest age (seconds) that may still be served stale. Default: ``stale_ttl``.
    lock_ttl   seconds before a refresh lock expires on its own. Must be longer than the slowest
               ``fetch`` can take, otherwise a second request starts a duplicate fetch.
    wait       longest a request waits for another request's cold fetch. Keep it well under the
               server's request timeout. If nothing arrives and nothing older is cached,
               ``UpstreamBusy`` is raised; the waiter never calls upstream itself.
    """
    max_stale = stale_ttl if max_stale is None else max_stale
    lock_key = f"{key}:refreshing"
    entry = _cache_get(key)
    now = time.time()

    if entry is not None:
        age = now - entry["at"]
        if age < fresh_ttl:
            return entry["v"]
        if age < max_stale:
            _refresh_in_background(key, lock_key, fetch, stale_ttl, lock_ttl)
            _note_stale(age)
            return entry["v"]

    return _fetch_now(key, lock_key, fetch, stale_ttl, lock_ttl, wait, fallback=entry)


def _refresh_in_background(key, lock_key, fetch, stale_ttl, lock_ttl):
    token = _try_lock(lock_key, lock_ttl)
    if token is None:
        return  # someone is already refreshing it

    def run():
        try:
            _store(key, fetch(), stale_ttl)
        except Exception as exc:
            logger.warning("swr_cache: background refresh of %s failed: %s", key, exc)
        finally:
            _release(lock_key, token)

    _spawn(run)


def _fallback_value(key, fallback):
    logger.warning("swr_cache: serving the older value for %s", key)
    _note_stale(time.time() - fallback["at"])
    return fallback["v"]


def _fetch_now(key, lock_key, fetch, stale_ttl, lock_ttl, wait, fallback):
    token = _try_lock(lock_key, lock_ttl)
    if token is not None:
        try:
            value = fetch()
        except Exception:
            if fallback is not None:
                return _fallback_value(key, fallback)
            raise
        else:
            _store(key, value, stale_ttl)
            return value
        finally:
            _release(lock_key, token)

    # Another request is already fetching: wait for its result rather than calling upstream again.
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.25)
        entry = _cache_get(key)
        if entry is not None and (fallback is None or entry["at"] > fallback["at"]):
            return entry["v"]
        if _cache_get(lock_key) is None:
            break  # the other fetch ended without storing anything (it failed)

    if fallback is not None:
        return _fallback_value(key, fallback)

    # Nothing arrived. If the holder is gone, one waiter may take over (the lock keeps the rest out);
    # everyone else gives up quickly instead of piling onto a struggling upstream.
    token = _try_lock(lock_key, lock_ttl)
    if token is None:
        raise UpstreamBusy(key)
    try:
        value = fetch()
        _store(key, value, stale_ttl)
        return value
    finally:
        _release(lock_key, token)
