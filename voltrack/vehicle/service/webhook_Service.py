import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

FRIENDLY_ERROR = "The alerts service couldn't complete the request. Please try again in a few minutes."

IST = ZoneInfo("Asia/Kolkata")

# /api/events/ never returns more than this per page (a larger page_size is silently cut to it).
EVENTS_MAX_PAGE_SIZE = 1000

SYMPTOMS_CACHE_KEY = "webhook_dtc_catalogue_v2"   # holds the raw catalogue rows
SYMPTOMS_CACHE_SECONDS = 60 * 60
SYMPTOMS_FAILURE_CACHE_SECONDS = 45     # after a failed lookup, don't retry for a moment
SYMPTOMS_TIMEOUT = 10
SYMPTOMS_MAP_CACHE_KEY = "webhook_dtc_symptoms_map_v2"   # the per-code lookup built from the catalogue


def _ist_day_to_utc(value, end=False):
    """An IST calendar day (YYYY-MM-DD) as the UTC datetime string /api/events/ expects.

    /api/events/ reads its dates as UTC, while the page (and /events-summary/, /dtc-alarm-counts/)
    work in IST days. Sent as-is, an IST day would miss its first 5h30m and include 5h30m of the
    next day, so convert the day's edges: start = IST midnight, end = the next IST midnight.
    Values that already carry a time, or are not a plain date, are passed through untouched.
    """
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    if end:
        day += timedelta(days=1)
    edge = datetime.combine(day, time.min, tzinfo=IST).astimezone(timezone.utc)
    return edge.strftime("%Y-%m-%dT%H:%M:%S")


def _friendly_error(where, exc):
    """Log the real failure (including the API's own message) and return text safe to show users.

    str(exc) for a failed request contains the upstream URL, so it must not reach the browser.
    """
    body = ""
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            body = response.text[:300]
        except Exception:
            body = ""
    # Transport/HTTP failures are expected upstream noise; anything else is likely
    # our own bug, so keep its traceback.
    expected = isinstance(exc, (requests.exceptions.RequestException, ValueError))
    logger.warning("webhook %s failed: %s %s", where, exc, body, exc_info=not expected)
    return FRIENDLY_ERROR


def _json_body(response, where):
    """response.json() that records status, content-type and a body snippet when the body isn't JSON."""
    try:
        return response.json()
    except ValueError:
        logger.warning(
            "webhook %s returned non-JSON: status=%s content-type=%s body=%r",
            where, response.status_code, response.headers.get("Content-Type"), response.text[:300],
        )
        raise


def fetch_alerts_page(vendor, spv=None, vehicle_number=None,
                      start_date=None, end_date=None,
                      page_size=200, cursor=None, dtc_code=None, timeout=300):
    """
    Fetch a single page of DTC alerts from the events API.

    API: GET /api/events
    Params:
        vendor, spv, page_size (max 1000),
        start_date, end_date (IST days given here; sent to the API as UTC datetimes),
        registration_number (optional), cursor (optional)

    Each result is one *session*: ``first_occurrence`` .. ``last_occurrence`` (``event_timestamp``
    is the last one). Vendors that do not track sessions leave first/last out.

    Returns:
        {
            "success"    : bool,
            "results"    : list,        # alert objects for this page
            "has_next"   : bool,
            "next_cursor": str | None,
            "error"      : str | None,
        }
    """
    try:
        params = {
            "vendor": vendor,
            "spv": spv,
            "page_size": max(1, min(int(page_size or EVENTS_MAX_PAGE_SIZE), EVENTS_MAX_PAGE_SIZE)),
        }
        if start_date:
            params["start_date"] = _ist_day_to_utc(start_date)
        if end_date:
            params["end_date"] = _ist_day_to_utc(end_date, end=True)
        if vehicle_number:
            params["registration_number"] = vehicle_number
        if dtc_code:
            params["dtc_code"] = dtc_code
        if cursor:
            params["cursor"] = cursor

        headers = {"Authorization": f"Bearer {settings.WEBHOOK_URL_ALERT_KEY}"}
        base_url = f"{settings.WEBHOOK_URL_ALERT}/events"

        response = requests.get(base_url, params=params, headers=headers, timeout=timeout)
        response.raise_for_status()
        data = _json_body(response, "events")

        return {
            "success":     True,
            "results":     data.get("results", []),
            "has_next":    data.get("has_next", False),
            "next_cursor": data.get("next_cursor"),
            "error":       None,
        }

    except Exception as e:
        return {
            "success":     False,
            "results":     [],
            "has_next":    False,
            "next_cursor": None,
            "error":       _friendly_error("events", e),
        }


def fetch_events_summary(vendor, spv=None, vehicle_number=None,
                         start_date=None, end_date=None,
                         page_size=1000, cursor=None):
    """
    Fetch a page of the per-(vehicle × dtc_code) event summary.

    API: GET /api/events-summary
    Params:
        vendor, spv, page_size,
        start_date (YYYY-MM-DD), end_date (YYYY-MM-DD),
        registration_number (optional), cursor (optional)

    Each result row is a unique (vehicle, dtc_code) pair with
    first_occurrence / last_occurrence timestamps.

    Returns:
        {
            "success"    : bool,
            "results"    : list,
            "has_next"   : bool,
            "next_cursor": str | None,
            "error"      : str | None,
        }
    """
    try:
        params = {
            "vendor": vendor,
            "page_size": page_size,
        }
        if spv:
            params["spv"] = spv
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if vehicle_number:
            params["registration_number"] = vehicle_number
        if cursor:
            params["cursor"] = cursor

        headers = {"Authorization": f"Bearer {settings.WEBHOOK_URL_ALERT_KEY}"}
        url = f"{settings.WEBHOOK_URL_ALERT}/events-summary"

        response = requests.get(url, params=params, headers=headers, timeout=300)
        response.raise_for_status()
        data = _json_body(response, "events-summary")

        return {
            "success":     True,
            "results":     data.get("results", []),
            "has_next":    data.get("has_next", False),
            "next_cursor": data.get("next_cursor"),
            "error":       None,
        }

    except Exception as e:
        return {
            "success":     False,
            "results":     [],
            "has_next":    False,
            "next_cursor": None,
            "error":       _friendly_error("events-summary", e),
        }


# Backward-compatible alias so existing callers (if any) don't break
def fetch_alerts(vendor, spv=None, vehicle_number=None,
                 start_date=None, end_date=None, page_size=200):
    return fetch_alerts_page(
        vendor=vendor, spv=spv, vehicle_number=vehicle_number,
        start_date=start_date, end_date=end_date, page_size=page_size,
    )


def fetch_dtc_alarm_counts(vendor, spv=None, start_date=None, end_date=None,vehicle_number=None):
    """
    Fetch DTC alarm counts per code from the counts API.

    API: GET /api/dtc-alarm-counts
    Params: vendor, spv, start_date (YYYY-MM-DD), end_date (YYYY-MM-DD)

    Returns:
        {
            "success": bool,
            "data":    list | dict,
            "error":   str | None,
        }
    """
    try:
        params = {"vendor": vendor}
        if spv:
            params["spv"] = spv
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if vehicle_number:
            params['registration_number']= vehicle_number    

        headers = {"Authorization": f"Bearer {settings.WEBHOOK_URL_ALERT_KEY}"}
        url = f"{settings.WEBHOOK_URL_ALERT}/dtc-alarm-counts"

        response = requests.get(url, params=params, headers=headers, timeout=300)
        response.raise_for_status()
        data = _json_body(response, "dtc-alarm-counts")

        return {"success": True, "data": data, "error": None}

    except Exception as e:
        return {"success": False, "data": [], "error": _friendly_error("dtc-alarm-counts", e)}


def fetch_dtc_catalogue(force=False):
    """The raw DTC catalogue: one record per unified code (~1,000), as the API returns them.

    API: GET /api/dtc-symptoms/  (not paginated). Each record has ``unified_dtc_code``,
    ``symptoms`` (list), ``causes`` (list) and ``precautions`` (text). The catalogue barely changes,
    so it is cached for an hour and shared by the alerts page, the exports and the DTC Resolution
    Guide. A failure returns [] and is remembered for only a few seconds, so a dead service does not
    make every request wait out the timeout. ``force`` ignores a remembered failure and asks again
    (used by exports, which must not silently run with an empty catalogue).
    """
    try:
        cached = None if force else cache.get(SYMPTOMS_CACHE_KEY)
    except Exception:
        cached = None
    if cached is not None:
        return cached

    try:
        headers = {"Authorization": f"Bearer {settings.WEBHOOK_URL_ALERT_KEY}"}
        url = f"{settings.WEBHOOK_URL_ALERT}/dtc-symptoms/"
        response = requests.get(url, headers=headers, timeout=SYMPTOMS_TIMEOUT)
        response.raise_for_status()
        data = _json_body(response, "dtc-symptoms")
    except Exception as e:
        _friendly_error("dtc-symptoms", e)
        try:
            cache.set(SYMPTOMS_CACHE_KEY, [], SYMPTOMS_FAILURE_CACHE_SECONDS)
        except Exception:
            pass
        return []

    rows = [r for r in (data or {}).get("results", []) if isinstance(r, dict)]
    try:
        cache.set(SYMPTOMS_CACHE_KEY, rows, SYMPTOMS_CACHE_SECONDS)
        cache.delete(SYMPTOMS_MAP_CACHE_KEY)      # the derived lookup is rebuilt from the new rows
    except Exception:
        pass
    return rows


def fetch_dtc_symptoms(force=False):
    """Precautions, symptoms and causes per unified DTC code, from the DTC catalogue.

    Events no longer carry this text, so the alerts page looks it up by ``unified_dtc_code``.
    A failure returns {} (the page just shows no symptoms).

    Returns { "<UNIFIED-CODE>": {"symptoms": [...], "causes": [...], "precautions": str} }
    """
    try:
        cached = None if force else cache.get(SYMPTOMS_MAP_CACHE_KEY)
    except Exception:
        cached = None
    if cached:
        return cached
    by_code = {}
    for row in fetch_dtc_catalogue(force=force):
        code = (row.get("unified_dtc_code") or "").strip().upper()
        if not code or code in by_code:
            continue                       # first record wins, as in the guide
        by_code[code] = {
            "symptoms": row.get("symptoms") if isinstance(row.get("symptoms"), list) else [],
            "causes": row.get("causes") if isinstance(row.get("causes"), list) else [],
            "precautions": row.get("precautions") or "",
        }
    if by_code:                                   # a failed lookup is not remembered here
        try:
            cache.set(SYMPTOMS_MAP_CACHE_KEY, by_code, SYMPTOMS_CACHE_SECONDS)
        except Exception:
            pass
    return by_code
