import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from vehicle.service.webhook_Service import fetch_alerts_page, fetch_dtc_alarm_counts
from vehicle.vendor_spv_list import SPV_VENDOR_MAP

IST = ZoneInfo("Asia/Kolkata")

MAJOR_MINOR_VENDORS = {"intangles"}

SEVERITY_ALIAS = {
    "Major": "High",
    "Minor": "Low",
}

NO_DATA_PROJECTS = {"STAR_CEMENT"}

QUICK_RANGES = [
    ("Yesterday", "yesterday"),
    ("7D",        "last7"),
    ("14D",       "last14"),
    ("1M",        "last30"),
]


def _format_date(d):
    return d.strftime("%Y-%m-%d")


def _resolve_dates(quick_range, start_date_param, end_date_param):
    """Return (start_str, end_str) for the given filter inputs."""
    today = datetime.now(IST).date()
    if quick_range == "today":
        return _format_date(today), _format_date(today)
    elif quick_range == "yesterday":
        yest = today - timedelta(days=1)
        return _format_date(yest), _format_date(yest)
    elif quick_range == "last7":
        return _format_date(today - timedelta(days=6)), _format_date(today)
    elif quick_range == "last14":
        return _format_date(today - timedelta(days=13)), _format_date(today)
    elif quick_range == "last30":
        return _format_date(today - timedelta(days=29)), _format_date(today)
    # Manual dates — fall back to today if empty
    return (
        start_date_param or _format_date(today),
        end_date_param   or _format_date(today),
    )


def _normalise_alert(alert, vendor, counts_by_code):
    """Normalise severity, parse timestamps, attach count. Mutates `alert`."""
    raw_severity = (alert.get("severity") or "").strip().title()
    if vendor in MAJOR_MINOR_VENDORS:
        raw_severity = SEVERITY_ALIAS.get(raw_severity, raw_severity)
    alert["severity"] = raw_severity

    ts_raw = alert.get("event_timestamp")
    if ts_raw:
        try:
            ts = datetime.fromisoformat(ts_raw)
            alert["event_timestamp_dt"]  = ts.astimezone(IST).isoformat()
            alert["event_timestamp_iso"] = ts.isoformat()
        except (ValueError, TypeError):
            alert["event_timestamp_dt"]  = None
            alert["event_timestamp_iso"] = ts_raw
    else:
        alert["event_timestamp_dt"]  = None
        alert["event_timestamp_iso"] = ""

    alert["alarm_count"] = counts_by_code.get(alert.get("dtc_code", ""), None)
    return alert


# ── Main page view ────────────────────────────────────────────────────────────

@login_required
def vehicle_alerts(request):
    """Render the DTC Alerts page with the first page of results (200 alerts)."""
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    quick_range      = request.GET.get("quick_range", "last7")
    start_date_param = request.GET.get("start_date", "").strip()
    end_date_param   = request.GET.get("end_date",   "").strip()
    vehicle_number   = request.GET.get("vehicle_number", "").strip() or None

    start_date, end_date = _resolve_dates(quick_range, start_date_param, end_date_param)

    base_ctx = {
        "spv":          spv,
        "vendor":       vendor,
        "vehicle_number": vehicle_number or "",
        "start_date":   start_date,
        "end_date":     end_date,
        "quick_range":  quick_range,
        "quick_ranges": QUICK_RANGES,
    }

    # Short-circuit for projects with no integration
    if spv in NO_DATA_PROJECTS:
        base_ctx.update({
            "no_data":       True,
            "results":       [],
            "critical_count": 0, "high_count": 0,
            "medium_count":  0,  "low_count":  0,
            "has_next":      False,
            "next_cursor":   "",
            "total_count":   0,
            "counts_by_code": "{}",
            "counts_list_json": "[]",
            "counts_summary":   {},
        })
        return render(request, "vehicle/vehicle_alerts.html", base_ctx)

    # ── Fetch counts (fast, small payload) ───────────────────────────────────
    counts_result = fetch_dtc_alarm_counts(
        vendor=vendor, spv=spv,
        start_date=start_date, end_date=end_date,
        vehicle_number=vehicle_number,
    )
    counts_by_code = {}   # { dtc_code: count }
    counts_list    = []   # [ {dtc_code, name, count}, ... ] sorted desc
    counts_summary = {}   # { total_events, unique_alarms }
    if counts_result.get("success"):
        raw = counts_result.get("data", {})
        # Real API shape: { "results": [...], "summary": {...}, "filters": {...} }
        if isinstance(raw, dict):
            raw_results = raw.get("results", [])
            counts_summary = raw.get("summary", {})
        elif isinstance(raw, list):
            raw_results = raw
        else:
            raw_results = []
        for item in raw_results:
            code  = item.get("dtc_code") or item.get("code") or ""
            count = item.get("count", 0)
            name  = item.get("name") or item.get("fault_name") or code
            if code:
                counts_by_code[code] = count
                counts_list.append({"dtc_code": code, "name": name, "count": count})
        counts_list.sort(key=lambda x: x["count"], reverse=True)

    results = []
    critical_count = high_count = medium_count = low_count = 0
    alerts_error = None
    has_next = False
    next_cursor = ""

    def _accumulate(page):
        nonlocal alerts_error, critical_count, high_count, medium_count, low_count
        if not page.get("success"):
            alerts_error = page.get("error")
            return
        for alert in page.get("results", []):
            _normalise_alert(alert, vendor, counts_by_code)
            sev = alert["severity"]
            if sev == "Critical":         critical_count += 1
            elif sev == "High":           high_count     += 1
            elif sev in ("Medium", "Med"): medium_count  += 1
            elif sev == "Low":            low_count      += 1
            results.append(alert)

    if vehicle_number:
        # Fetch ALL pages for a specific vehicle so no alerts are missed
        # even if the vehicle's data starts on a later cursor page.
        cursor = None
        for _ in range(20):  # safety cap
            page = fetch_alerts_page(
                vendor=vendor, spv=spv,
                vehicle_number=vehicle_number,
                start_date=start_date, end_date=end_date,
                page_size=5000, cursor=cursor,
            )
            _accumulate(page)
            if not page.get("has_next") or not page.get("next_cursor"):
                break
            cursor = page["next_cursor"]
        # has_next / next_cursor stay False/"" — all data is already loaded
    else:
        # Fleet view: load first page only; user can load more via the button.
        page1 = fetch_alerts_page(
            vendor=vendor, spv=spv,
            vehicle_number=None,
            start_date=start_date, end_date=end_date,
            page_size=5000,
        )
        _accumulate(page1)
        if page1.get("success"):
            has_next   = page1.get("has_next", False)
            next_cursor = page1.get("next_cursor") or ""

    base_ctx.update({
        "no_data":        alerts_error is not None and not results,
        "alerts_error":   alerts_error,
        "results":        results,
        "critical_count": critical_count,
        "high_count":     high_count,
        "medium_count":   medium_count,
        "low_count":      low_count,
        "has_next":       has_next,
        "next_cursor":    next_cursor,
        "total_count":    len(results),
        "counts_by_code": json.dumps(counts_by_code),
        "counts_list_json": json.dumps(counts_list),
        "counts_summary":   counts_summary,
        "alerts_json":    json.dumps(results, default=str),
    })
    return render(request, "vehicle/vehicle_alerts.html", base_ctx)


# ── JSON API: fetch next page ─────────────────────────────────────────────────

@login_required
def vehicle_alerts_next_page(request):
    """
    AJAX endpoint: fetch the next page of DTC alerts by cursor.

    GET /vehicle/alerts/api/next-page/?cursor=<cursor>&start_date=...&end_date=...&vehicle_number=...

    Returns JSON:
        {
            "success":     bool,
            "results":     list,   # normalised alert objects
            "has_next":    bool,
            "next_cursor": str | None,
            "error":       str | None,
        }
    """
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    cursor         = request.GET.get("cursor", "").strip() or None
    start_date     = request.GET.get("start_date", "").strip() or None
    end_date       = request.GET.get("end_date",   "").strip() or None
    vehicle_number = request.GET.get("vehicle_number", "").strip() or None
    try:
        page_size = int(request.GET.get("page_size", 5000))
    except (ValueError, TypeError):
        page_size = 5000

    if not cursor:
        return JsonResponse({"success": False, "error": "Missing cursor", "results": [], "has_next": False}, status=400)

    # Fetch counts to keep the count column consistent
    counts_result = fetch_dtc_alarm_counts(
        vendor=vendor, spv=spv,
        start_date=start_date, end_date=end_date,
        vehicle_number=vehicle_number,
    )
    counts_by_code = {}
    if counts_result.get("success"):
        raw = counts_result.get("data", {})
        if isinstance(raw, dict):
            raw_results = raw.get("results", [])
        elif isinstance(raw, list):
            raw_results = raw
        else:
            raw_results = []
        for item in raw_results:
            code  = item.get("dtc_code") or item.get("code") or ""
            count = item.get("count", 0)
            if code:
                counts_by_code[code] = count

    page = fetch_alerts_page(
        vendor=vendor, spv=spv,
        vehicle_number=vehicle_number,
        start_date=start_date, end_date=end_date,
        page_size=page_size, cursor=cursor,
    )

    if not page.get("success"):
        return JsonResponse({
            "success":     False,
            "error":       page.get("error", "Unknown error"),
            "results":     [],
            "has_next":    False,
            "next_cursor": None,
        }, status=500)

    results = []
    for alert in page.get("results", []):
        _normalise_alert(alert, vendor, counts_by_code)
        results.append(alert)

    return JsonResponse({
        "success":     True,
        "results":     results,
        "has_next":    page.get("has_next", False),
        "next_cursor": page.get("next_cursor"),
        "error":       None,
    })


# ── JSON API: live vehicle search (all pages) ─────────────────────────────────

@login_required
def vehicle_alerts_search(request):
    """
    AJAX: fetch ALL alerts for a specific vehicle across all cursor pages.

    GET /vehicle/alerts/api/search/?vehicle_number=...&start_date=...&end_date=...

    Returns JSON:
        {
            "success":        bool,
            "alerts":         list,
            "counts_list":    list,
            "counts_summary": dict,
            "counts_by_code": dict,
            "severity_counts": {critical, high, medium, low},
            "error":          str | None,
        }
    """
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    vehicle_number = request.GET.get("vehicle_number", "").strip() or None
    start_date     = request.GET.get("start_date", "").strip() or None
    end_date       = request.GET.get("end_date",   "").strip() or None

    if not vehicle_number:
        return JsonResponse({"success": False, "error": "vehicle_number required"}, status=400)

    counts_result = fetch_dtc_alarm_counts(
        vendor=vendor, spv=spv,
        start_date=start_date, end_date=end_date,
        vehicle_number=vehicle_number,
    )
    counts_by_code = {}
    counts_list    = []
    counts_summary = {}
    if counts_result.get("success"):
        raw = counts_result.get("data", {})
        if isinstance(raw, dict):
            raw_results  = raw.get("results", [])
            counts_summary = raw.get("summary", {})
        elif isinstance(raw, list):
            raw_results = raw
        else:
            raw_results = []
        for item in raw_results:
            code  = item.get("dtc_code") or item.get("code") or ""
            count = item.get("count", 0)
            name  = item.get("name") or item.get("fault_name") or code
            if code:
                counts_by_code[code] = count
                counts_list.append({"dtc_code": code, "name": name, "count": count})
        counts_list.sort(key=lambda x: x["count"], reverse=True)

    results = []
    critical_count = high_count = medium_count = low_count = 0
    alerts_error   = None
    cursor         = None

    for _ in range(20):
        page = fetch_alerts_page(
            vendor=vendor, spv=spv,
            vehicle_number=vehicle_number,
            start_date=start_date, end_date=end_date,
            page_size=5000, cursor=cursor,
        )
        if not page.get("success"):
            alerts_error = page.get("error")
            break
        for alert in page.get("results", []):
            _normalise_alert(alert, vendor, counts_by_code)
            sev = alert["severity"]
            if sev == "Critical":          critical_count += 1
            elif sev == "High":            high_count     += 1
            elif sev in ("Medium", "Med"): medium_count   += 1
            elif sev == "Low":             low_count      += 1
            results.append(alert)
        if not page.get("has_next") or not page.get("next_cursor"):
            break
        cursor = page["next_cursor"]

    return HttpResponse(
        json.dumps({
            "success":        not alerts_error or bool(results),
            "alerts":         results,
            "counts_list":    counts_list,
            "counts_summary": counts_summary,
            "counts_by_code": counts_by_code,
            "severity_counts": {
                "critical": critical_count,
                "high":     high_count,
                "medium":   medium_count,
                "low":      low_count,
            },
            "error": alerts_error,
        }, default=str),
        content_type="application/json",
    )