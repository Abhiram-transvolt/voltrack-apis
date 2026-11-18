"""Cached, shared fetch of the processed API's /analytics/soc-discharge rows.

The Energy Consumption page, the Fleet Mileage page and the tear sheet's mileage history all read
the same rows for the same project and dates, so each visit used to repeat the same slow, paged
upstream calls. This keeps one copy in the cache.

What is (not) cached:
* only a fetch that completed -- a page that failed part-way gives a partial list, which must not
  be served again for the next hour;
* never an empty result -- data for a day can arrive late, and "nothing yet" would stick;
* ranges that reach yesterday or today for a few minutes only (they are still filling in); older
  ranges are final and are kept for an hour.
"""
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
PAGE_LIMIT = 1500
HTTP_TIMEOUT = 30
RECENT_TTL = 5 * 60          # a range that still includes yesterday/today
FINAL_TTL = 60 * 60          # a range that ended before yesterday
MAX_CACHED_ROWS = 50_000     # keeps one entry to a few MB; a bigger range is simply fetched each time
CACHE_PREFIX = "soc_discharge:v1"


def _day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value), "%Y-%m-%d").date()


def _ttl_for(end):
    """How long a fetched range may be reused (seconds)."""
    yesterday = datetime.now(IST).date() - timedelta(days=1)
    return RECENT_TTL if end >= yesterday else FINAL_TTL


def _cache_key(project, vendor, start, end):
    return f"{CACHE_PREFIX}:{project}:{vendor}:{start:%Y-%m-%d}:{end:%Y-%m-%d}"


def _download(project, vendor, start, end):
    """-> (rows, complete): every page of the range, and whether all of it arrived."""
    url = f"{settings.VOLTRACK_API_BASE_URL}/analytics/soc-discharge"
    headers = {}
    token = getattr(settings, "PROCESSED_API_TOKEN", None)
    if token:
        headers["x-api-key"] = token
    params = {"start_date": f"{start:%Y-%m-%d}", "end_date": f"{end:%Y-%m-%d}",
              "spv": project, "vendor": vendor, "limit": PAGE_LIMIT}

    rows, cursor = [], None
    with requests.Session() as http:                     # one connection for every page
        while True:
            page_params = {**params, "cursor": cursor} if cursor else params
            try:
                resp = http.get(url, params=page_params, headers=headers, timeout=HTTP_TIMEOUT)
                resp.raise_for_status()
                body = resp.json()
            except Exception as exc:
                logger.error("soc-discharge fetch failed for %s/%s %s..%s (%d rows so far): %s",
                             project, vendor, start, end, len(rows), exc)
                return rows, False
            rows.extend(body.get("data", []))
            cursor = (body.get("pagination") or {}).get("next_cursor")
            if not cursor:
                return rows, True


def fetch_soc_discharge_rows(project, vendor, start_date, end_date):
    """The /analytics/soc-discharge rows for one project + vendor over an inclusive date range.

    -> (rows, complete). ``complete`` is False when a page failed: ``rows`` is then only what
    arrived, exactly as the callers always handled it, and nothing is cached.
    """
    start, end = _day(start_date), _day(end_date)
    key = _cache_key(project, vendor, start, end)
    try:
        cached = cache.get(key)
    except Exception:                      # cache down: just fetch
        cached = None
    if cached is not None:
        return cached, True

    rows, complete = _download(project, vendor, start, end)
    if complete and rows and len(rows) <= MAX_CACHED_ROWS:
        try:
            cache.set(key, rows, _ttl_for(end))
        except Exception:
            logger.warning("soc-discharge cache write failed for %s", key, exc_info=True)
    return rows, complete
