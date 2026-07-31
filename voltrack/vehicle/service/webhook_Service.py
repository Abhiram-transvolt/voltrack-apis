import requests
from django.conf import settings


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
        data = response.json()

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
            "error":       str(e),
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
        data = response.json()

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
            "error":       str(e),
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
        data = response.json()

        return {"success": True, "data": data, "error": None}

    except Exception as e:
        return {"success": False, "data": [], "error": str(e)}
