import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from vehicle.service.webhook_Service import (
    fetch_alerts_page,
    fetch_dtc_alarm_counts,
    fetch_events_summary,
)
from vehicle.vendor_spv_list import SPV_VENDOR_MAP

IST = ZoneInfo("Asia/Kolkata")

MAJOR_MINOR_VENDORS = {"intangles"}

SEVERITY_ALIAS = {
    "Major": "High",
    "Minor": "Low",
}

# Projects with no DTC data yet: the page shows "Coming soon" and makes no API calls
# (every JSON endpoint and the exports short-circuit on this set).
# Before enabling JM_BAXI / GTI: SPV_VENDOR_MAP gives them "eim", which the alerts API
# rejects ("Unsupported vendor 'eim'") -- add a _VENDOR_OVERRIDE entry (e.g. "livetracker").
NO_DATA_PROJECTS = {"STAR_CEMENT", "JM_BAXI", "GTI", "VECV"}

# DTC Alerts pulls from the webhook API under a different vendor than the
# rest of the app uses for some projects. Scoped to this page only -- other
# views keep using SPV_VENDOR_MAP as-is.
#   ULTRATECH: SPV_VENDOR_MAP says "intangles"; the alerts API serves it as "iplt".
_VENDOR_OVERRIDE = {"ULTRATECH": "iplt"}


def _vendor_for(spv: str) -> str:
    return _VENDOR_OVERRIDE.get(spv) or SPV_VENDOR_MAP.get(spv, "intangles")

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


def _norm_severity(raw, vendor):
    """Title-case a severity string and map Major/Minor to High/Low."""
    sev = (raw or "").strip().title()
    if vendor in MAJOR_MINOR_VENDORS:
        sev = SEVERITY_ALIAS.get(sev, sev)
    return sev


def _normalise_alert(alert, vendor, counts_by_code):
    """Normalise severity, parse timestamps, attach count. Mutates `alert`."""
    alert["severity"] = _norm_severity(alert.get("severity"), vendor)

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


def _parse_ts(ts_raw):
    """Return (ist_iso, original_iso) for an ISO timestamp string."""
    if not ts_raw:
        return None, ""
    try:
        ts = datetime.fromisoformat(ts_raw)
        return ts.astimezone(IST).isoformat(), ts.isoformat()
    except (ValueError, TypeError):
        return None, ts_raw


def _normalise_summary_row(row, vendor):
    """Normalise a row from the events-summary API. Mutates `row`."""
    row["severity"] = _norm_severity(row.get("severity"), vendor)

    first_dt, first_iso = _parse_ts(row.get("first_occurrence"))
    last_dt,  _         = _parse_ts(row.get("last_occurrence"))
    # Mirror event-mode timestamp fields so client-side sorting and the
    # "First Occ." column work unchanged in summary mode.
    row["event_timestamp_dt"]  = first_dt
    row["event_timestamp_iso"] = first_iso
    row["last_occurrence_dt"]  = last_dt
    return row


def _parse_counts(counts_result, vendor):
    """Parse a dtc-alarm-counts result → (counts_by_code, counts_list, counts_summary)."""
    counts_by_code = {}   # { dtc_code: count }
    counts_list    = []   # [ {dtc_code, name, count, severity}, ... ] sorted desc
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
                counts_list.append({
                    "dtc_code": code,
                    "name":     name,
                    "count":    count,
                    "severity": _norm_severity(item.get("severity"), vendor),
                })
        # Severity first (Critical → High → Medium → Low), count desc within
        sev_order = {"Critical": 0, "High": 1, "Medium": 2, "Med": 2, "Low": 3}
        counts_list.sort(key=lambda x: (sev_order.get(x["severity"], 4), -x["count"]))
    return counts_by_code, counts_list, counts_summary


# ── Main page view ────────────────────────────────────────────────────────────

@login_required
def vehicle_alerts(request):
    """
    Render the DTC Alerts page shell immediately.

    The upstream webhook API can take tens of seconds per call, so this view
    makes NO upstream requests — the browser fetches the dataset via the
    JSON endpoints (summary-data for the fleet, search for one vehicle)
    while the page shows its loading indicators.
    """
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)

    quick_range      = request.GET.get("quick_range", "").strip()
    start_date_param = request.GET.get("start_date", "").strip()
    end_date_param   = request.GET.get("end_date",   "").strip()
    vehicle_number   = request.GET.get("vehicle_number", "").strip() or None

    if not quick_range and not start_date_param and not end_date_param:
        quick_range = "today"

    start_date, end_date = _resolve_dates(quick_range, start_date_param, end_date_param)

    return render(request, "vehicle/vehicle_alerts.html", {
        "spv":            spv,
        "vendor":         vendor,
        "vehicle_number": vehicle_number or "",
        "start_date":     start_date,
        "end_date":       end_date,
        "quick_range":    quick_range,
        "quick_ranges":   QUICK_RANGES,
        # Fleet view shows the per-(vehicle × dtc) summary; a specific
        # vehicle shows its raw events.
        "summary_mode":   not bool(vehicle_number),
        "no_data":        spv in NO_DATA_PROJECTS,
        "spv_label":      spv.replace("_", " "),
        # Empty placeholders — the real dataset arrives via AJAX
        "results":        [],
        "critical_count": 0, "high_count": 0,
        "medium_count":   0, "low_count":  0,
        "has_next":       False,
        "next_cursor":    "",
        "total_count":    0,
        "counts_by_code": "{}",
        "counts_list_json": "[]",
        "counts_summary": {},
        "alerts_json":    "[]",
    })


# ── JSON API: fleet summary dataset (initial page load) ───────────────────────

@login_required
def vehicle_alerts_summary_data(request):
    """
    AJAX: the fleet dataset for the initial page load — per-(vehicle × dtc)
    summary rows plus DTC alarm counts. The two upstream calls are
    independent, so they run in parallel.

    GET /vehicle/alerts/api/summary-data/?start_date=...&end_date=...

    Returns JSON (same shape as the vehicle search endpoint):
        { success, alerts, counts_list, counts_summary, counts_by_code,
          severity_counts, error }
    """
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({
            "success": True, "alerts": [], "counts_list": [],
            "counts_summary": {}, "counts_by_code": {},
            "severity_counts": {"critical": 0, "high": 0, "medium": 0, "low": 0},
            "error": None,
        })

    start_date = request.GET.get("start_date", "").strip() or None
    end_date   = request.GET.get("end_date",   "").strip() or None

    def _load_summary():
        rows, error, cursor = [], None, None
        for _ in range(20):  # safety cap
            page = fetch_events_summary(
                vendor=vendor, spv=spv,
                start_date=start_date, end_date=end_date,
                page_size=1000, cursor=cursor,
            )
            if not page.get("success"):
                error = page.get("error")
                break
            rows.extend(page.get("results", []))
            if not page.get("has_next") or not page.get("next_cursor"):
                break
            cursor = page["next_cursor"]
        return rows, error

    with ThreadPoolExecutor(max_workers=2) as ex:
        counts_future  = ex.submit(
            fetch_dtc_alarm_counts,
            vendor=vendor, spv=spv,
            start_date=start_date, end_date=end_date,
        )
        summary_future = ex.submit(_load_summary)
        counts_result          = counts_future.result()
        raw_rows, alerts_error = summary_future.result()

    counts_by_code, counts_list, counts_summary = _parse_counts(counts_result, vendor)

    results = []
    critical_count = high_count = medium_count = low_count = 0
    for row in raw_rows:
        _normalise_summary_row(row, vendor)
        sev = row["severity"]
        if sev == "Critical":          critical_count += 1
        elif sev == "High":            high_count     += 1
        elif sev in ("Medium", "Med"): medium_count   += 1
        elif sev == "Low":             low_count      += 1
        results.append(row)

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
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({"success": True, "results": [], "has_next": False, "next_cursor": None, "error": None})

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

    # Counts (kept for the count column) and the events page are independent
    # upstream calls — fetch them in parallel.
    with ThreadPoolExecutor(max_workers=2) as ex:
        counts_future = ex.submit(
            fetch_dtc_alarm_counts,
            vendor=vendor, spv=spv,
            start_date=start_date, end_date=end_date,
            vehicle_number=vehicle_number,
        )
        page_future = ex.submit(
            fetch_alerts_page,
            vendor=vendor, spv=spv,
            vehicle_number=vehicle_number,
            start_date=start_date, end_date=end_date,
            page_size=page_size, cursor=cursor,
        )
        counts_result = counts_future.result()
        page          = page_future.result()

    counts_by_code, _, _ = _parse_counts(counts_result, vendor)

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
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({
            "success": True, "alerts": [], "counts_list": [],
            "counts_summary": {}, "counts_by_code": {},
            "severity_counts": {"critical": 0, "high": 0, "medium": 0, "low": 0},
            "error": None,
        })

    vehicle_number = request.GET.get("vehicle_number", "").strip() or None
    start_date     = request.GET.get("start_date", "").strip() or None
    end_date       = request.GET.get("end_date",   "").strip() or None
    dtc_code       = request.GET.get("dtc_code",   "").strip() or None

    if not vehicle_number:
        return JsonResponse({"success": False, "error": "vehicle_number required"}, status=400)

    # The counts fetch runs concurrently with the (sequential) events pagination.
    with ThreadPoolExecutor(max_workers=1) as ex:
        counts_future = ex.submit(
            fetch_dtc_alarm_counts,
            vendor=vendor, spv=spv,
            start_date=start_date, end_date=end_date,
            vehicle_number=vehicle_number,
        )

        results = []
        critical_count = high_count = medium_count = low_count = 0
        alerts_error   = None
        cursor         = None

        for _ in range(20):
            page = fetch_alerts_page(
                vendor=vendor, spv=spv,
                vehicle_number=vehicle_number,
                start_date=start_date, end_date=end_date,
                page_size=5000, cursor=cursor, dtc_code=dtc_code,
            )
            if not page.get("success"):
                alerts_error = page.get("error")
                break
            for alert in page.get("results", []):
                _normalise_alert(alert, vendor, {})
                sev = alert["severity"]
                if sev == "Critical":          critical_count += 1
                elif sev == "High":            high_count     += 1
                elif sev in ("Medium", "Med"): medium_count   += 1
                elif sev == "Low":             low_count      += 1
                results.append(alert)
            if not page.get("has_next") or not page.get("next_cursor"):
                break
            cursor = page["next_cursor"]

        counts_result = counts_future.result()

    counts_by_code, counts_list, counts_summary = _parse_counts(counts_result, vendor)
    # Attach per-code counts now that they are available
    for alert in results:
        alert["alarm_count"] = counts_by_code.get(alert.get("dtc_code", ""), None)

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


# ── JSON API: events for one vehicle / DTC code (summary-row expand) ──────────

@login_required
def vehicle_alerts_events(request):
    """
    AJAX: fetch the raw events for one vehicle (optionally one DTC code).
    Used by the summary table's expand dropdown — skips the counts fetch.

    GET /vehicle/alerts/api/events/?vehicle_number=...&dtc_code=...&start_date=...&end_date=...

    Returns JSON: { "success": bool, "alerts": list, "error": str | None }
    """
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({"success": True, "alerts": [], "error": None})

    vehicle_number = request.GET.get("vehicle_number", "").strip() or None
    dtc_code       = request.GET.get("dtc_code",   "").strip() or None
    start_date     = request.GET.get("start_date", "").strip() or None
    end_date       = request.GET.get("end_date",   "").strip() or None

    if not vehicle_number:
        return JsonResponse({"success": False, "error": "vehicle_number required", "alerts": []}, status=400)

    results      = []
    alerts_error = None
    cursor       = None
    for _ in range(20):  # safety cap
        page = fetch_alerts_page(
            vendor=vendor, spv=spv,
            vehicle_number=vehicle_number,
            start_date=start_date, end_date=end_date,
            page_size=5000, cursor=cursor, dtc_code=dtc_code,
        )
        if not page.get("success"):
            alerts_error = page.get("error")
            break
        for alert in page.get("results", []):
            _normalise_alert(alert, vendor, {})
            results.append(alert)
        if not page.get("has_next") or not page.get("next_cursor"):
            break
        cursor = page["next_cursor"]

    return HttpResponse(
        json.dumps({
            "success": not alerts_error or bool(results),
            "alerts":  results,
            "error":   alerts_error,
        }, default=str),
        content_type="application/json",
    )