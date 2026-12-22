import hashlib
import hmac
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from vehicle.service import alerts_cache
from vehicle.service.dtc_codes import keep_largest, public_code, scrub
from vehicle.service.webhook_Service import (
    EVENTS_MAX_PAGE_SIZE,
    fetch_alerts_page,
    fetch_dtc_alarm_counts,
    fetch_dtc_symptoms,
    fetch_events_summary,
)
from vehicle.vendor_spv_list import SPV_VENDOR_MAP
from dashboard.project_routing import project_to_slug
from dashboard.spv_registry import derived, SPV_REGISTRY, projects_where, projects_with

logger = logging.getLogger(__name__)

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
NO_DATA_PROJECTS = derived(lambda: set(SPV_REGISTRY) - projects_with("dtc"))

# DTC Alerts pulls from the webhook API under a different vendor than the
# rest of the app uses for some projects. Scoped to this page only -- other
# views keep using SPV_VENDOR_MAP as-is.
#   ULTRATECH: SPV_VENDOR_MAP says "intangles"; the alerts API serves it as "iplt".
_VENDOR_OVERRIDE = derived(lambda: {spv: c.alerts_vendor for spv, c in SPV_REGISTRY.items() if c.alerts_vendor})


# The events API returns at most EVENTS_MAX_PAGE_SIZE sessions a page, so a loop over its pages
# needs plenty of them: this many pages is 100,000 sessions for one vehicle.
MAX_EVENT_PAGES = 100


def _vendor_for(spv: str) -> str:
    return _VENDOR_OVERRIDE.get(spv) or SPV_VENDOR_MAP.get(spv, "intangles")

QUICK_RANGES = [
    ("Yesterday", "yesterday"),
    ("7D",        "last7"),
    ("14D",       "last14"),
    ("1M",        "last30"),
]


SEVERITY_KEYS = {"Critical": "critical", "High": "high", "Medium": "medium", "Med": "medium", "Low": "low"}


def _new_severity_counts():
    # "unknown" = no severity yet (common for EKA VCU/HVAC faults), kept so the counts add up
    return {"critical": 0, "high": 0, "medium": 0, "low": 0, "unknown": 0}


def _count_severity(counts, severity):
    counts[SEVERITY_KEYS.get(severity, "unknown")] += 1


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


def _parse_ts(ts_raw):
    """Return (ist_iso, original_iso) for an ISO timestamp string."""
    if not ts_raw:
        return None, ""
    try:
        ts = datetime.fromisoformat(ts_raw)
        return ts.astimezone(IST).isoformat(), ts.isoformat()
    except (ValueError, TypeError):
        return None, ts_raw


def _session_seconds(first_raw, last_raw):
    """Length of a session in whole seconds, or None when either end can't be read."""
    try:
        seconds = (datetime.fromisoformat(last_raw) - datetime.fromisoformat(first_raw)).total_seconds()
    except (ValueError, TypeError):
        return None
    return max(0, int(seconds))


def _attach_session(alert):
    """Add IST first/last occurrence and the session length to an events-API row.

    Each row of /api/events/ is one session. ``event_timestamp`` is its last occurrence. Vendors
    that do not track sessions leave first/last out, so those fall back to ``event_timestamp``
    (a session of zero length). Mutates `alert`.
    """
    last_raw = alert.get("last_occurrence") or alert.get("event_timestamp")
    first_raw = alert.get("first_occurrence") or last_raw
    alert["first_occurrence_dt"], _ = _parse_ts(first_raw)
    alert["last_occurrence_dt"], _ = _parse_ts(last_raw)
    alert["triggered_at_dt"], _ = _parse_ts(alert.get("triggered_at"))
    alert["received_at_dt"], _ = _parse_ts(alert.get("received_at"))
    alert["duration_seconds"] = _session_seconds(first_raw, last_raw) if first_raw and last_raw else None
    return alert


def _attach_symptoms(alert, symptoms):
    """Events no longer carry symptoms/causes: add them from the DTC catalogue by unified code.
    Text already on the row (older API) is kept. Mutates `alert`."""
    entry = (symptoms or {}).get((alert.get("unified_dtc_code") or "").strip().upper()) or {}
    if not isinstance(alert.get("symptoms"), list) or not alert["symptoms"]:
        alert["symptoms"] = entry.get("symptoms", [])
    if not isinstance(alert.get("causes"), list) or not alert["causes"]:
        alert["causes"] = entry.get("causes", [])
    if not alert.get("precautions"):
        alert["precautions"] = entry.get("precautions", "")
    return alert


def _normalise_alert(alert, vendor, counts_by_code, symptoms=None):
    """Normalise severity, parse timestamps, attach count, session bounds and symptoms.
    Mutates `alert`."""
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

    _attach_session(alert)
    _attach_symptoms(alert, symptoms)
    alert["code"] = public_code(alert)
    alert["alarm_count"] = counts_by_code.get(alert["code"], None)
    scrub(alert)          # the vendor's own code / id are not sent to the browser
    return alert


def _normalise_summary_row(row, vendor):
    """Normalise a row from the events-summary API. Mutates `row`."""
    row["severity"] = _norm_severity(row.get("severity"), vendor)

    first_dt, first_iso = _parse_ts(row.get("first_occurrence"))
    last_dt,  _         = _parse_ts(row.get("last_occurrence"))
    # Mirror event-mode timestamp fields so client-side sorting and the
    # "First Occ." column work unchanged in summary mode.
    row["event_timestamp_dt"]  = first_dt
    row["event_timestamp_iso"] = first_iso
    row["first_occurrence_dt"] = first_dt
    row["last_occurrence_dt"]  = last_dt
    row["code"] = public_code(row)
    scrub(row)            # the vendor's own code / id are not sent to the browser
    return row


def _parse_counts(counts_result, vendor):
    """Parse a dtc-alarm-counts result → (counts_by_code, counts_list, counts_summary).

    Everything is keyed by the unified code (``code``); the vendor's code is not passed on."""
    counts_by_code = {}   # { code: count }
    counts_list    = []   # [ {code, name, count, severity}, ... ] sorted desc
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
            if not isinstance(item, dict):
                continue
            code  = public_code(item)
            count = item.get("count", 0)
            # The counts API names an alarm in `description` (older versions: `name`).
            name  = item.get("description") or item.get("name") or item.get("fault_name") or code
            # A code can come back several times (one row per description + severity) and each
            # count is distinct vehicles, so rows must not be added together -- keep the largest.
            counts_by_code[code] = keep_largest(counts_by_code.get(code), count)
            counts_list.append({
                "code":     code,
                "name":     name,
                "count":    count,
                "severity": _norm_severity(item.get("severity"), vendor),
            })
        # Severity first (Critical → High → Medium → Low), count desc within
        sev_order = {"Critical": 0, "High": 1, "Medium": 2, "Med": 2, "Low": 3}
        counts_list.sort(key=lambda x: (sev_order.get(x["severity"], 4), -x["count"]))
    return counts_by_code, counts_list, counts_summary


def _fleet_scope(request, spv):
    """Who and what a browser-saved copy of the fleet data belongs to: this user, this login session and
    this project. A saved copy is only reused under the same scope, so another person signing in on the
    same tab (a new session) can never be shown the previous person's data."""
    raw = f"{request.user.pk}|{request.session.session_key or ''}|{spv}"
    key = ("dtc-alarms-browser-copy|" + str(settings.SECRET_KEY)).encode("utf-8")
    return hmac.new(key, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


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
    # ?dtc_code=<unified code> (from the DTC Resolution Guide): the page shows only that code.
    dtc_code         = re.sub(r"[^A-Za-z0-9._\- ]", "", request.GET.get("dtc_code", "")).strip()[:80].upper()

    if not quick_range and not start_date_param and not end_date_param:
        quick_range = "today"

    start_date, end_date = _resolve_dates(quick_range, start_date_param, end_date_param)

    return render(request, "vehicle/vehicle_alerts.html", {
        "spv":            spv,
        "vendor":         vendor,
        "vehicle_number": vehicle_number or "",
        "dtc_code":       dtc_code,
        "start_date":     start_date,
        "end_date":       end_date,
        "quick_range":    quick_range,
        "quick_ranges":   QUICK_RANGES,
        # Fleet view shows the per-(vehicle × dtc) summary; a specific
        # vehicle shows its raw events.
        "summary_mode":   not bool(vehicle_number),
        "no_data":        spv in NO_DATA_PROJECTS,
        "dtc_extra_column": spv in projects_where("dtc_extra_column"),
        # The page's own requests (data, search, downloads) carry the project in their URL. Without
        # it they use the session's project, and the session is shared by every tab: another tab on
        # a different project would silently switch what this page loads and downloads.
        "project_prefix": f"/{project_to_slug(spv)}" if project_to_slug(spv) else "",
        "fleet_scope":    _fleet_scope(request, spv),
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

def _build_summary(spv, vendor, start_date, end_date):
    """Fetch and assemble the fleet dataset. -> (json_text, cacheable). Only a complete result (no failed
    page, counts loaded, not cut at the page cap, not empty) is cacheable."""
    started = time.monotonic()
    timings = {}

    def _load_summary():
        t0 = time.monotonic()
        rows, error, cursor, pages, complete = [], None, None, 0, False
        for _ in range(MAX_EVENT_PAGES):  # safety cap
            pages += 1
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
                complete = True
                break
            cursor = page["next_cursor"]
        timings["summary_s"], timings["pages"] = time.monotonic() - t0, pages
        return rows, error, complete

    def _timed_counts():
        t0 = time.monotonic()
        result = fetch_dtc_alarm_counts(vendor=vendor, spv=spv, start_date=start_date, end_date=end_date)
        timings["counts_s"] = time.monotonic() - t0
        return result

    with ThreadPoolExecutor(max_workers=3) as ex:
        counts_future   = ex.submit(_timed_counts)
        symptoms_future = ex.submit(fetch_dtc_symptoms)
        summary_future  = ex.submit(_load_summary)
        counts_result                       = counts_future.result()
        raw_rows, alerts_error, all_pages   = summary_future.result()
        symptoms                            = symptoms_future.result()

    counts_by_code, counts_list, counts_summary = _parse_counts(counts_result, vendor)

    results = []
    severity_counts = _new_severity_counts()
    for row in raw_rows:
        _normalise_summary_row(row, vendor)
        _count_severity(severity_counts, row["severity"])
        results.append(row)

    # Symptoms/causes for the details dialog, once per code rather than copied onto every row.
    symptoms_by_code = {}
    for row in results:
        code = (row.get("unified_dtc_code") or "").strip().upper()
        if code and code in symptoms:
            symptoms_by_code[code] = symptoms[code]

    cacheable = bool(results) and not alerts_error and all_pages and bool(counts_result.get("success"))
    body = json.dumps({
        "success":        not alerts_error or bool(results),
        "alerts":         results,
        "counts_list":    counts_list,
        "counts_summary": counts_summary,
        "counts_by_code": counts_by_code,
        "severity_counts": severity_counts,
        "symptoms_by_code": symptoms_by_code,
        "error": alerts_error,
        # False when the result was cut short (page cap, a failed page or counts call): the page says so
        # and does not keep it in the browser
        "complete":       cacheable,
        # when this copy was built, so the page can say how fresh it is
        "generated_at":   datetime.now(IST).isoformat(),
    }, default=str)

    logger.info(
        "dtc alarms summary built spv=%s range=%s..%s rows=%d pages=%s summary=%.1fs counts=%.1fs total=%.1fs",
        spv, start_date, end_date, len(results), timings.get("pages"),
        timings.get("summary_s", 0), timings.get("counts_s", 0), time.monotonic() - started,
    )
    return body, cacheable


@login_required
def vehicle_alerts_summary_data(request):
    """
    AJAX: the fleet dataset for the initial page load — per-(vehicle × dtc)
    summary rows plus DTC alarm counts. The two upstream calls are
    independent, so they run in parallel, and a finished result is cached on the server
    (see ``vehicle.service.alerts_cache``) so repeat visits do not wait for the upstream API again.

    GET /vehicle/alerts/api/summary-data/?start_date=...&end_date=...[&refresh=1]

    Returns JSON (same shape as the vehicle search endpoint):
        { success, alerts, counts_list, counts_summary, counts_by_code,
          severity_counts, error, generated_at }
    ``refresh=1`` skips the stored copy (unless it was built in the last few seconds).
    """
    started = time.monotonic()
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({
            "success": True, "alerts": [], "counts_list": [],
            "counts_summary": {}, "counts_by_code": {},
            "severity_counts": _new_severity_counts(),
            "error": None,
        })

    try:
        start_date, end_date = alerts_cache.clean_range(request.GET.get("start_date"), request.GET.get("end_date"))
    except alerts_cache.BadRequest as exc:
        return alerts_cache.bad_request(exc)
    refresh    = request.GET.get("refresh") == "1" and alerts_cache.may_refresh(request)

    key = alerts_cache.make_key("summary", vendor, spv, start_date, end_date)
    body, how = alerts_cache.cached_json(
        key, alerts_cache.ttl_for(end_date),
        lambda: _build_summary(spv, vendor, start_date, end_date), refresh=refresh,
    )
    return alerts_cache.json_response(body, how, started)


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
    try:
        start_date, end_date = alerts_cache.clean_range(request.GET.get("start_date"), request.GET.get("end_date"))
        vehicle_number = alerts_cache.clean_vehicle(request.GET.get("vehicle_number"))
    except alerts_cache.BadRequest as exc:
        return alerts_cache.bad_request(exc)
    try:
        page_size = int(request.GET.get("page_size", EVENTS_MAX_PAGE_SIZE))
    except (ValueError, TypeError):
        page_size = EVENTS_MAX_PAGE_SIZE

    if not cursor:
        return JsonResponse({"success": False, "error": "Missing cursor", "results": [], "has_next": False}, status=400)

    # Counts (kept for the count column), the symptoms catalogue and the events page are
    # independent upstream calls — fetch them in parallel.
    with ThreadPoolExecutor(max_workers=3) as ex:
        symptoms_future = ex.submit(fetch_dtc_symptoms)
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
        symptoms      = symptoms_future.result()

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
        _normalise_alert(alert, vendor, counts_by_code, symptoms)
        results.append(alert)

    return JsonResponse({
        "success":     True,
        "results":     results,
        "has_next":    page.get("has_next", False),
        "next_cursor": page.get("next_cursor"),
        "error":       None,
    })


# ── JSON API: live vehicle search (all pages) ─────────────────────────────────

def _build_search(spv, vendor, vehicle_number, start_date, end_date):
    """All events for one vehicle plus its counts. -> (json_text, cacheable)."""
    # The counts and symptoms fetches run concurrently with the (sequential) events pagination.
    with ThreadPoolExecutor(max_workers=2) as ex:
        counts_future = ex.submit(
            fetch_dtc_alarm_counts,
            vendor=vendor, spv=spv,
            start_date=start_date, end_date=end_date,
            vehicle_number=vehicle_number,
        )
        symptoms_future = ex.submit(fetch_dtc_symptoms)

        results = []
        severity_counts = _new_severity_counts()
        raw_events     = []
        alerts_error   = None
        complete       = False
        cursor         = None

        for _ in range(MAX_EVENT_PAGES):
            page = fetch_alerts_page(
                vendor=vendor, spv=spv,
                vehicle_number=vehicle_number,
                start_date=start_date, end_date=end_date,
                page_size=EVENTS_MAX_PAGE_SIZE, cursor=cursor,
            )
            if not page.get("success"):
                alerts_error = page.get("error")
                break
            raw_events.extend(page.get("results", []))
            if not page.get("has_next") or not page.get("next_cursor"):
                complete = True
                break
            cursor = page["next_cursor"]

        counts_result = counts_future.result()
        symptoms      = symptoms_future.result()

    for alert in raw_events:
        _normalise_alert(alert, vendor, {}, symptoms)
        _count_severity(severity_counts, alert["severity"])
        results.append(alert)

    counts_by_code, counts_list, counts_summary = _parse_counts(counts_result, vendor)
    # Attach per-code counts now that they are available
    for alert in results:
        alert["alarm_count"] = counts_by_code.get(alert.get("code"), None)

    cacheable = bool(results) and not alerts_error and complete and bool(counts_result.get("success"))
    body = json.dumps({
        "success":        not alerts_error or bool(results),
        "alerts":         results,
        "counts_list":    counts_list,
        "counts_summary": counts_summary,
        "counts_by_code": counts_by_code,
        "severity_counts": severity_counts,
        "error": alerts_error,
        "complete":       cacheable,
        "generated_at":   datetime.now(IST).isoformat(),
    }, default=str)
    return body, cacheable


@login_required
def vehicle_alerts_search(request):
    """
    AJAX: fetch ALL alerts for a specific vehicle across all cursor pages (cached like the summary).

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
    started = time.monotonic()
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({
            "success": True, "alerts": [], "counts_list": [],
            "counts_summary": {}, "counts_by_code": {},
            "severity_counts": _new_severity_counts(),
            "error": None,
        })

    try:
        vehicle_number = alerts_cache.clean_vehicle(request.GET.get("vehicle_number"))
        start_date, end_date = alerts_cache.clean_range(request.GET.get("start_date"), request.GET.get("end_date"))
    except alerts_cache.BadRequest as exc:
        return alerts_cache.bad_request(exc)

    if not vehicle_number:
        return JsonResponse({"success": False, "error": "vehicle_number required"}, status=400)

    key = alerts_cache.make_key("search", vendor, spv, vehicle_number, start_date, end_date)
    body, how = alerts_cache.cached_json(
        key, alerts_cache.ttl_for(end_date),
        lambda: _build_search(spv, vendor, vehicle_number, start_date, end_date),
    )
    return alerts_cache.json_response(body, how, started)


# ── JSON API: events for one vehicle / DTC code (summary-row expand) ──────────

def _build_events(spv, vendor, vehicle_number, start_date, end_date):
    """All raw events for one vehicle. -> (json_text, cacheable). One copy serves every code the user
    expands, so the code filter is applied afterwards (the vendor's code is never asked for)."""
    results      = []
    alerts_error = None
    complete     = False
    cursor       = None
    symptoms     = fetch_dtc_symptoms()
    for _ in range(MAX_EVENT_PAGES):  # safety cap
        page = fetch_alerts_page(
            vendor=vendor, spv=spv,
            vehicle_number=vehicle_number,
            start_date=start_date, end_date=end_date,
            page_size=EVENTS_MAX_PAGE_SIZE, cursor=cursor,
        )
        if not page.get("success"):
            alerts_error = page.get("error")
            break
        for alert in page.get("results", []):
            _normalise_alert(alert, vendor, {}, symptoms)
            results.append(alert)
        if not page.get("has_next") or not page.get("next_cursor"):
            complete = True
            break
        cursor = page["next_cursor"]

    cacheable = bool(results) and not alerts_error and complete
    body = json.dumps({
        "success": not alerts_error or bool(results),
        "alerts":  results,
        "error":   alerts_error,
        "complete": cacheable,
    }, default=str)
    return body, cacheable


@login_required
def vehicle_alerts_events(request):
    """
    AJAX: fetch the raw events for one vehicle (optionally one DTC code).
    Used by the summary table's expand dropdown — skips the counts fetch. Cached like the summary.

    GET /vehicle/alerts/api/events/?vehicle_number=...&code=<unified code>&start_date=...&end_date=...

    Returns JSON: { "success": bool, "alerts": list, "error": str | None }
    """
    started = time.monotonic()
    spv    = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({"success": True, "alerts": [], "error": None})

    code           = request.GET.get("code", "").strip().upper()[:80] or None
    try:
        vehicle_number = alerts_cache.clean_vehicle(request.GET.get("vehicle_number"))
        start_date, end_date = alerts_cache.clean_range(request.GET.get("start_date"), request.GET.get("end_date"))
    except alerts_cache.BadRequest as exc:
        return alerts_cache.bad_request(exc)

    if not vehicle_number:
        return JsonResponse({"success": False, "error": "vehicle_number required", "alerts": []}, status=400)

    key = alerts_cache.make_key("events", vendor, spv, vehicle_number, start_date, end_date)
    ttl = alerts_cache.ttl_for(end_date)
    if code:
        # The filtered answer is kept too, so expanding the same row again does not re-read and
        # re-write the vehicle's whole event list.
        code_key = alerts_cache.make_key("events-code", vendor, spv, vehicle_number, start_date, end_date, code)
        body = alerts_cache.read_cached(code_key)
        if body is not None:
            return alerts_cache.json_response(body, "hit", started)
    body, how = alerts_cache.cached_json(
        key, ttl, lambda: _build_events(spv, vendor, vehicle_number, start_date, end_date),
    )
    if code:
        data = json.loads(body)
        data["alerts"] = [a for a in data.get("alerts", []) if a.get("code") == code]
        body = json.dumps(data, default=str)
        if data.get("complete"):
            alerts_cache.write_cached(code_key, body, ttl)
    return alerts_cache.json_response(body, how, started)
