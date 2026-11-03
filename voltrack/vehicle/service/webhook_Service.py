import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

FRIENDLY_ERROR = "The alerts service couldn't complete the request. Please try again in a few minutes."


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
                      page_size=200, cursor=None, dtc_code=None):
    """
    Fetch a single page of DTC alerts from the events API.

    API: GET /api/events
    Params:
        vendor, spv, page_size,
        start_date_raw (YYYY-MM-DD), end_date_raw (YYYY-MM-DD),
        vehicle_number (optional), cursor (optional)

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
            "page_size": page_size,
        }
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if vehicle_number:
            params["registration_number"] = vehicle_number
        if dtc_code:
            params["dtc_code"] = dtc_code
        if cursor:
            params["cursor"] = cursor

        headers = {"Authorization": f"Bearer {settings.WEBHOOK_URL_ALERT_KEY}"}
        base_url = f"{settings.WEBHOOK_URL_ALERT}/events"

        response = requests.get(base_url, params=params, headers=headers, timeout=300)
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
