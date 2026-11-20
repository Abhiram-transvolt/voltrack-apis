"""DTC Resolution Guide (RBAC page 311): a searchable reference for the maintenance team.

Two data sources, kept apart so each can be cached on its own:

* the DTC catalogue (symptoms, causes, precautions for every unified code). It is the same for every
  project and changes rarely, so the browser may keep it for an hour;
* the fleet context (which of those codes the selected project's vehicles actually raised lately, how
  many vehicles, and the description / severity / vendor code seen), from the counts API: one cheap
  call, cached on the server for a few minutes.

The page shell makes no upstream calls; the browser loads the two JSON endpoints in parallel and does
the searching itself.
"""
import json
import logging
import re
from datetime import datetime, timedelta

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.utils.cache import patch_cache_control

from dashboard.project_routing import project_to_slug
import time

from vehicle.service import alerts_cache
from vehicle.service.dtc_codes import keep_largest
from vehicle.service.webhook_Service import IST, fetch_dtc_alarm_counts, fetch_dtc_catalogue
from vehicle.views.vehicle_alerts import NO_DATA_PROJECTS, _norm_severity, _vendor_for

logger = logging.getLogger(__name__)

WINDOW_CHOICES = (7, 30, 90)          # days of fleet history the page offers
DEFAULT_WINDOW = 7
FLEET_CACHE_SECONDS = 10 * 60
CATALOGUE_BROWSER_SECONDS = 60 * 60
SEVERITY_RANK = {"Critical": 0, "High": 1, "Medium": 2, "Med": 2, "Low": 3}


# ── catalogue ────────────────────────────────────────────────────────────────

_STEP = re.compile(r"(\d{1,2})\.\s+(.*?)(?=\s+\d{1,2}\.\s+|\s*$)", re.S)


def split_steps(text):
    """The catalogue writes precautions as one run-on text: "1. Log the fault. 2. Read the codes.".
    Split it into steps so they can be shown as a list. Text that is not numbered 1, 2, 3 ... in order
    is returned whole, as a single step."""
    text = (text or "").strip()
    if not text:
        return []
    if not text.startswith("1."):
        return [text]
    found = _STEP.findall(text)
    if len(found) < 2 or [int(n) for n, _ in found] != list(range(1, len(found) + 1)):
        return [text]
    return [body.strip() for _n, body in found if body.strip()]


def _strings(value):
    return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []


def build_catalogue(rows):
    """Compact JSON-ready records, one per unified code, sorted by code.

    {code, system, subsystem, symptoms[], causes[], steps[]}. The code reads SYSTEM-SUBSYSTEM-FAULT
    (e.g. VCU-BMSA-CURLIM), which gives the system / subsystem filters for free.
    """
    out = {}
    for row in rows:
        code = (row.get("unified_dtc_code") or "").strip().upper()
        if not code or code in out:
            continue
        parts = code.split("-")
        out[code] = {
            "code": code,
            "system": parts[0],
            "subsystem": parts[1] if len(parts) > 2 else "",
            "symptoms": _strings(row.get("symptoms")),
            "causes": _strings(row.get("causes")),
            "steps": split_steps(row.get("precautions")),
        }
    return sorted(out.values(), key=lambda r: r["code"])


# ── fleet context ────────────────────────────────────────────────────────────

def build_fleet(counts_result, vendor):
    """Per unified code: vehicles affected, and the description and severity seen.

    Vendor ("master") codes such as 95.61 are never passed on: the guide speaks unified codes only, and
    a row without a unified code is skipped rather than falling back to the vendor one.

    The counts API returns one row per (code, description, severity) and each ``count`` is a number of
    distinct vehicles, so rows for one code are not added together (a vehicle could sit in two of
    them): the largest is the figure shown, which can only under-state, never over-state.
    -> ({UNIFIED: {vehicles, description, severity}}, summary)
    """
    raw = counts_result.get("data") if counts_result.get("success") else None
    if isinstance(raw, dict):
        rows, summary = raw.get("results", []), raw.get("summary", {}) or {}
    elif isinstance(raw, list):
        rows, summary = raw, {}
    else:
        rows, summary = [], {}

    codes = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        code = (item.get("unified_dtc_code") or "").strip().upper()
        if not code:
            continue
        count = item.get("count") or 0
        severity = _norm_severity(item.get("severity"), vendor)
        entry = codes.setdefault(code, {"vehicles": 0, "description": "", "severity": ""})
        if count >= entry["vehicles"] and (item.get("description") or entry["description"] == ""):
            entry["description"] = item.get("description") or entry["description"]
        entry["vehicles"] = keep_largest(entry["vehicles"], count)
        if SEVERITY_RANK.get(severity, 4) < SEVERITY_RANK.get(entry["severity"], 5):
            entry["severity"] = severity               # the most serious one seen
    return codes, summary


def _window(days):
    today = datetime.now(IST).date()
    return (today - timedelta(days=days - 1)).isoformat(), today.isoformat()


def _days_param(request):
    try:
        days = int(request.GET.get("days", DEFAULT_WINDOW))
    except (TypeError, ValueError):
        return DEFAULT_WINDOW
    return days if days in WINDOW_CHOICES else DEFAULT_WINDOW


# ── views ────────────────────────────────────────────────────────────────────

@login_required
def dtc_guide(request):
    """The page shell. No upstream calls: the browser fetches the catalogue and the fleet context."""
    spv = request.session.get("selected_project", "ULTRATECH")
    slug = project_to_slug(spv)
    return render(request, "vehicle/dtc_guide.html", {
        "spv": spv,
        "spv_label": spv.replace("_", " "),
        "no_fleet_data": spv in NO_DATA_PROJECTS,
        "window_choices": WINDOW_CHOICES,
        "default_window": DEFAULT_WINDOW,
        # the page's own requests carry the project in their URL, so another tab on a different
        # project cannot change what this page loads
        "project_prefix": f"/{slug}" if slug else "",
    })


@login_required
def dtc_guide_catalogue(request):
    """AJAX: the whole catalogue (same for every project). The browser keeps it for an hour."""
    rows = fetch_dtc_catalogue()
    if not rows:
        response = JsonResponse({"success": False, "codes": [],
                                 "error": "The DTC catalogue is unavailable right now. Please try again in a few minutes."})
        response["Cache-Control"] = "no-store"       # never let a failure stick in the browser
        return response
    response = JsonResponse({"success": True, "codes": build_catalogue(rows), "error": None})
    patch_cache_control(response, private=True, max_age=CATALOGUE_BROWSER_SECONDS)
    return response


@login_required
def dtc_guide_fleet(request):
    """AJAX: what the selected project's fleet raised in the last 7 / 30 / 90 days."""
    spv = request.session.get("selected_project", "ULTRATECH")
    vendor = _vendor_for(spv)
    days = _days_param(request)
    start, end = _window(days)

    if spv in NO_DATA_PROJECTS:
        return JsonResponse({"success": True, "available": False, "days": days, "codes": {}, "summary": {}, "error": None})

    # One fetch per project and window however many people open the guide at once, and only a real
    # (non-empty) answer is kept -- an empty one may just be data that has not arrived yet.
    def build():
        result = fetch_dtc_alarm_counts(vendor=vendor, spv=spv, start_date=start, end_date=end)
        if not result.get("success"):
            # The guide still works without fleet context; say so instead of failing the page.
            return json.dumps({"success": False, "available": True, "days": days, "codes": {}, "summary": {},
                               "error": "Fleet activity couldn't be loaded right now."}), False
        codes, summary = build_fleet(result, vendor)
        payload = {"success": True, "available": True, "days": days, "start": start, "end": end,
                   "codes": codes, "summary": summary, "error": None}
        return json.dumps(payload), bool(codes)

    key = alerts_cache.make_key("guide-fleet", vendor, spv, start, end)
    started = time.monotonic()
    body, how = alerts_cache.cached_json(key, FLEET_CACHE_SECONDS, build)
    response = alerts_cache.json_response(body, how, started)
    patch_cache_control(response, private=True, no_cache=True)      # per project and user session; never shared
    return response
