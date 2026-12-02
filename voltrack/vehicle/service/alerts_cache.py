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
import re
import time
import zlib
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.http import HttpResponse, JsonResponse

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
KEY_PREFIX = "dtc_alarms:v3"      # v3: keyed stand-in codes and a `complete` flag (older copies lack both)
RECENT_TTL = 5 * 60            # a range that includes yesterday / today
FINAL_TTL = 60 * 60            # a range that ended before yesterday
MAX_STORED_BYTES = 10 * 1024 * 1024    # compressed; bigger than any real fleet-month
LOCK_SECONDS = 150             # a builder that dies cannot block others for longer than this
WAIT_SECONDS = 60              # how long a second request waits for the first before building its own
POLL_SECONDS = 0.5
NEGATIVE_TTL = 10              # a partial / failed / empty result is shared with waiters this long, not built again by each
REFRESH_USER_GAP = 10          # one user's "Refresh" is honoured at most this often
MAX_RANGE_DAYS = 93            # the longest date range a request may ask for
VEHICLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,39}$")


class BadRequest(ValueError):
    """A request parameter that must not reach the cache or the upstream API."""


def clean_range(start, end):
    """Validate a date range -> (start, end) as YYYY-MM-DD strings, or (None, None) when neither is given.

    Anything else (a bad format, start after end, a span over ``MAX_RANGE_DAYS``, only one end given)
    raises ``BadRequest``, so a client cannot mint unlimited cache keys or force very wide upstream pulls."""
    start, end = (start or "").strip(), (end or "").strip()
    if not start and not end:
        return None, None
    if not (start and end):
        raise BadRequest("Give both a start and an end date.")
    try:
        d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise BadRequest("Dates must look like YYYY-MM-DD.")
    if d0 > d1:
        raise BadRequest("The start date is after the end date.")
    if (d1 - d0).days >= MAX_RANGE_DAYS:
        raise BadRequest(f"Choose a range of at most {MAX_RANGE_DAYS} days.")
    return d0.isoformat(), d1.isoformat()


def clean_vehicle(value):
    value = (value or "").strip()
    if not value:
        return None
    if not VEHICLE_RE.match(value):
        raise BadRequest("That vehicle number is not valid.")
    return value


def bad_request(exc):
    return JsonResponse({"success": False, "error": str(exc), "alerts": []}, status=400)


def may_refresh(request):
    """True when this user may force a rebuild now (one per ``REFRESH_USER_GAP`` seconds)."""
    who = getattr(getattr(request, "user", None), "pk", None) or "anon"
    try:
        return bool(cache.add(f"{KEY_PREFIX}:refresh-gap:{who}", 1, REFRESH_USER_GAP))
    except Exception:
        return True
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
    digest = hashlib.sha1("|".join("" if p is None else str(p) for p in parts).encode("utf-8"), usedforsecurity=False).hexdigest()[:24]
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


def _write_negative(key, body):
    try:
        cache.set(key + ":nc", zlib.compress(body.encode("utf-8"), 1), NEGATIVE_TTL)
    except Exception:
        pass


def cached_json(key, ttl, build, refresh=False):
    """The JSON text for ``key``, from the cache or built by ``build()``.

    ``build()`` returns ``(json_text, cacheable)``. -> ``(json_text, how)`` with ``how`` one of
    ``hit`` (served from the cache), ``miss`` (built here), ``wait`` (another request built it while
    this one waited) or ``bypass`` (built here because the cache could not be used).
    ``refresh`` skips the stored copy, unless it was only just built. If the rebuild then comes out
    partial or failed, the stored copy is served instead (``how`` = ``stale``) rather than the worse result.
    """
    stale = None
    if refresh:
        try:
            refresh = cache.get(key + ":recent") is None
        except Exception:
            refresh = True
        if refresh:
            stale = _read(key)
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
            try:
                cache.delete(key + ":nc")          # a failure from an earlier build must not reach this build's waiters
            except Exception:
                pass
            body, cacheable = build()
            if cacheable:
                _write(key, body, ttl)
                return body, "miss"
            if stale is not None:
                return stale, "stale"
            _write_negative(key, body)             # waiters reuse this instead of each building their own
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
        if body is None:
            body = _read(key + ":nc")           # the builder's partial / failed / empty answer
        if body is not None:
            return body, "wait"
        try:
            if cache.get(lock) is None:        # they are gone (crashed or timed out) without any result
                break
        except Exception:
            break
    body, _ = build()                           # build our own; not stored, the other builder owns the key
    return body, "bypass"


def read_cached(key):
    """The stored JSON text for ``key`` or None (no lock, no building)."""
    return _read(key)


def write_cached(key, body, ttl):
    _write(key, body, ttl)


def json_response(body, how, started):
    """The HTTP response, with how it was served (visible in the browser's Network tab)."""
    response = HttpResponse(body, content_type="application/json")
    total_ms = (time.monotonic() - started) * 1000
    response["Server-Timing"] = f'cache;desc="{how}", total;dur={total_ms:.0f}'
    if how == "stale":
        response["X-Data-Stale"] = "1"          # the refresh failed, so this is the earlier copy
    return response
