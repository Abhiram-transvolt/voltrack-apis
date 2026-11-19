"""Server-side cache for the DTC Alarms page's data endpoints.

The upstream alerts API is slow (the summary alone can take many one-by-one pages), and until now every
visit, reload and date change repeated all of it. This keeps one copy of each finished response.

Rules, in the order they matter:

* only a COMPLETE result is cached -- a failed page, a failed counts call, a result cut at the page cap
  or an empty result (late data may still arrive) is returned to the user but never stored;
* a range that still reaches yesterday or today is kept briefly (it is still filling in); an older range
  is final and is kept longer;
* one fetch per range: while one request is building a response, other requests for the same range wait
  for it instead of each calling the upstream API (the "stampede" that makes a slow API slower);
* a cache that is down never breaks the page -- the response is simply built every time;
* the stored value is the finished JSON, compressed, so a hit costs almost nothing.
"""
import hashlib
import logging
import time
import zlib
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.http import HttpResponse

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
KEY_PREFIX = "dtc_alarms:v2"      # v2: responses no longer carry the vendor codes
RECENT_TTL = 5 * 60            # a range that includes yesterday / today
FINAL_TTL = 60 * 60            # a range that ended before yesterday
MAX_STORED_BYTES = 10 * 1024 * 1024    # compressed; bigger than any real fleet-month
LOCK_SECONDS = 150             # a builder that dies cannot block others for longer than this
WAIT_SECONDS = 100             # how long a second request waits for the first before building its own
POLL_SECONDS = 0.5
REFRESH_COOLDOWN = 30          # "Refresh" is ignored when the stored copy is younger than this


def ttl_for(end_date):
    """Seconds a finished response for a range ending on ``end_date`` (YYYY-MM-DD) may be reused."""
    try:
        end = date.fromisoformat(str(end_date))
    except (TypeError, ValueError):
        return RECENT_TTL
    yesterday = datetime.now(IST).date() - timedelta(days=1)
    return RECENT_TTL if end >= yesterday else FINAL_TTL


def make_key(kind, *parts):
    """A cache key that is safe for any backend whatever the parts contain (vehicle numbers, spaces)."""
    digest = hashlib.sha1("|".join("" if p is None else str(p) for p in parts).encode("utf-8")).hexdigest()[:24]
    return f"{KEY_PREFIX}:{kind}:{digest}"


def _read(key):
    try:
        blob = cache.get(key)
    except Exception:
        return None
    if blob is None:
        return None
    try:
        return zlib.decompress(blob).decode("utf-8")
    except Exception:
        logger.warning("dtc alarms cache entry %s is unreadable; ignoring it", key)
        return None


def _write(key, body, ttl):
    try:
        blob = zlib.compress(body.encode("utf-8"), 3)
        if len(blob) > MAX_STORED_BYTES:
            logger.info("dtc alarms response for %s is %d bytes compressed; not cached", key, len(blob))
            return
        cache.set(key, blob, ttl)
        cache.set(key + ":recent", 1, REFRESH_COOLDOWN)
    except Exception:
        logger.warning("dtc alarms cache write failed for %s", key, exc_info=True)


def cached_json(key, ttl, build, refresh=False):
    """The JSON text for ``key``, from the cache or built by ``build()``.

    ``build()`` returns ``(json_text, cacheable)``. -> ``(json_text, how)`` with ``how`` one of
    ``hit`` (served from the cache), ``miss`` (built here), ``wait`` (another request built it while
    this one waited) or ``bypass`` (built here because the cache could not be used).
    ``refresh`` skips the stored copy, unless it was only just built.
    """
    if refresh:
        try:
            refresh = cache.get(key + ":recent") is None
        except Exception:
            refresh = True
    if not refresh:
        body = _read(key)
        if body is not None:
            return body, "hit"

    lock = key + ":lock"
    try:
        builder = cache.add(lock, "1", LOCK_SECONDS)       # atomic: exactly one request wins
    except Exception:
        body, _ = build()                                  # cache is down: just build
        return body, "bypass"

    if builder:
        try:
            body, cacheable = build()
            if cacheable:
                _write(key, body, ttl)
            return body, "miss"
        finally:
            try:
                cache.delete(lock)
            except Exception:
                pass

    # Someone else is already fetching this range: wait for their result.
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        body = _read(key)
        if body is not None:
            return body, "wait"
        try:
            if cache.get(lock) is None:        # they finished without storing anything (partial / failed)
                break
        except Exception:
            break
    body, _ = build()                           # build our own; not stored, the other builder owns the key
    return body, "bypass"


def json_response(body, how, started):
    """The HTTP response, with how it was served (visible in the browser's Network tab)."""
    response = HttpResponse(body, content_type="application/json")
    total_ms = (time.monotonic() - started) * 1000
    response["Server-Timing"] = f'cache;desc="{how}", total;dur={total_ms:.0f}'
    return response
