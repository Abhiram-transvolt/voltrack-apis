import os
import re
import requests
import json
import csv
import logging
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from dashboard.services.live_obd_service import compute_live_alerts, extract_min_soc

logger = logging.getLogger(__name__)

LOW_SOC_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/low-soc-sessions"
LIVE_ALERTS_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/livealerts"

IST = ZoneInfo("Asia/Kolkata")

# One bar per session stops being readable (and overflows the browser's maximum
# canvas size, which renders a blank chart) on wide date ranges, so the
# "Minimum SOC per Session" chart plots only the lowest-SOC sessions.
CHART_MAX_SESSIONS = 100


def _safe_filename_part(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return "unknown"
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", value)


def to_ist(dt_str):
    if not dt_str:
        return "-"
    try:
        dt = datetime.fromisoformat(str(dt_str))
        if dt.tzinfo is None:
            # API already returns IST-local timestamps; treat naive values as IST
            # instead of UTC so we don't add the +5:30 offset a second time.
            dt = dt.replace(tzinfo=IST)
        dt_ist = dt.astimezone(IST)
        return dt_ist.strftime("%d %b %Y, %I:%M %p")
    except Exception:
        return str(dt_str)


def format_duration(duration_val):
    if duration_val is None:
        return "-"
    try:
        if isinstance(duration_val, str):
            parts = duration_val.split(":")
            if len(parts) == 3:
                h, m, s = int(parts[0]), int(parts[1]), int(float(parts[2]))
                return f"{h:02d}:{m:02d}:{s:02d}"
        # API returns duration in minutes (e.g. '10.37' -> 10 min 22 s), so
        # convert to seconds before breaking down into HH:MM:SS.
        total_seconds = int(round(float(duration_val) * 60))
        h = total_seconds // 3600
        m = (total_seconds % 3600) // 60
        s = total_seconds % 60
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        return str(duration_val)


def fetch_all_pages(params, timeout=15):
    """Fetch all pages using cursor-based pagination, return flat list of rows."""
    all_rows = []
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}

    response = requests.get(LOW_SOC_API_URL, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    all_rows.extend(data.get("data", []))

    pagination = data.get("pagination", {})
    while pagination.get("has_next") and pagination.get("next_cursor"):
        cursor_params = {**params, "cursor": pagination["next_cursor"]}
        resp = requests.get(LOW_SOC_API_URL, params=cursor_params, headers=headers, timeout=timeout)
        resp.raise_for_status()
        page_data = resp.json()
        all_rows.extend(page_data.get("data", []))
        pagination = page_data.get("pagination", {})

    return all_rows


@login_required
def low_soc_report(request):
    selected_project = request.session.get("selected_project", "ULTRATECH")

    mapped_vendors = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = (mapped_vendors[0] if mapped_vendors else "").strip().lower()

    # Default to yesterday's data when no range is chosen; the Live Events dropdown
    # is the only place that shows last-24h / live data.
    yesterday = (datetime.now() - timedelta(days=1)).date().strftime("%Y-%m-%d")

    start_date = request.GET.get("start_date", "").strip() or yesterday
    end_date = request.GET.get("end_date", "").strip() or yesterday
    registration_number = request.GET.get("registration_number", "").strip()
    spv = selected_project
    export_csv = request.GET.get("export_csv", "")

    context = {
        "vendor": vendor,
        "start_date": start_date,
        "end_date": end_date,
        "registration_number": registration_number,
        "spv": spv,
        "data": [],
        "total": 0,
        "error": None,
        "stats": {
            "total_events": "--",
            "most_affected": "--",
            "avg_min_soc": "--",
        },
        "chart_labels": json.dumps([]),
        "chart_min_soc": json.dumps([]),
        "chart_freq_labels": json.dumps([]),
        "chart_freq_counts": json.dumps([]),
    }

    if not vendor:
        context["error"] = f"No vendor mapping configured for project {selected_project}."
        return render(request, "reports/low_soc_report.html", context)

    try:
        params = {"vendor": vendor, "spv": spv}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if registration_number:
            params["registration_number"] = registration_number

        # Fetch all rows via cursor pagination
        rows = fetch_all_pages(params)

        # Enrich rows — format datetimes, duration, normalise min_soc field
        for row in rows:
            row["start_time"] = to_ist(row.get("start_time"))
            row["end_time"] = to_ist(row.get("end_time"))
            row["lowest_soc_time"] = to_ist(row.get("lowest_soc_time"))
            row["duration"] = format_duration(row.get("duration"))

            # New API uses min_soc; normalise to minimum_soc for template compatibility
            if "minimum_soc" not in row or row.get("minimum_soc") is None:
                raw = row.get("min_soc")
                try:
                    row["minimum_soc"] = float(raw) if raw is not None else None
                except (ValueError, TypeError):
                    row["minimum_soc"] = None
            else:
                try:
                    row["minimum_soc"] = float(row["minimum_soc"])
                except (ValueError, TypeError):
                    row["minimum_soc"] = None

        # CSV export
        if export_csv and rows:
            http_response = HttpResponse(content_type="text/csv")
            safe_spv = _safe_filename_part(spv)
            safe_vendor = _safe_filename_part(vendor)
            safe_start = _safe_filename_part(start_date or "default")
            safe_end = _safe_filename_part(end_date or "default")
            filename = f"low_soc_sessions_{safe_spv}_{safe_vendor}_{safe_start}_to_{safe_end}.csv"
            http_response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(http_response)
            writer.writerow([
                "Registration", "SPV", "Vendor",
                "Start Time (IST)", "End Time (IST)", "Duration (HH:MM:SS)",
                "Minimum SOC (%)", "Lowest SOC Time (IST)",
                "Readings Count",
            ])
            for row in rows:
                writer.writerow([
                    row.get("registration_number", ""),
                    row.get("spv", ""),
                    row.get("vendor", ""),
                    row.get("start_time", ""),
                    row.get("end_time", ""),
                    row.get("duration", ""),
                    row.get("minimum_soc", ""),
                    row.get("lowest_soc_time", ""),
                    row.get("readings_count", ""),
                ])
            return http_response

        # Summary stats
        total = len(rows)
        most_affected = "--"
        avg_min_soc = "--"

        if rows:
            reg_counts = Counter(
                r["registration_number"] for r in rows if r.get("registration_number")
            )
            if reg_counts:
                most_affected = reg_counts.most_common(1)[0][0]

            soc_values = [
                r["minimum_soc"] for r in rows if r.get("minimum_soc") is not None
            ]
            if soc_values:
                avg_min_soc = f"{sum(soc_values) / len(soc_values):.1f}"

        # Chart 1 — Min SOC per session sorted ascending (lowest first)
        sorted_rows_by_soc = sorted(
            rows,
            key=lambda r: r["minimum_soc"] if r.get("minimum_soc") is not None else 0,
        )
        # Sessions with no SOC value can't be plotted.
        plottable = [r for r in sorted_rows_by_soc if r.get("minimum_soc") is not None]
        chart_rows = plottable[:CHART_MAX_SESSIONS]
        chart_labels = [r.get("registration_number", "") for r in chart_rows]
        chart_min_soc = [r["minimum_soc"] for r in chart_rows]
        chart_note = (
            f"Showing the lowest {len(chart_rows)} of {len(plottable)} sessions"
            if len(plottable) > len(chart_rows) else ""
        )

        # Chart 2 — Frequency per vehicle (top 20)
        freq_counter = Counter(
            r["registration_number"] for r in rows if r.get("registration_number")
        )
        top_freq = freq_counter.most_common(20)
        chart_freq_labels = [item[0] for item in top_freq]
        chart_freq_counts = [item[1] for item in top_freq]

        context.update({
            "data": rows,
            "total": total,
            "stats": {
                "total_events": total,
                "most_affected": most_affected,
                "avg_min_soc": avg_min_soc,
            },
            "chart_labels": json.dumps(chart_labels),
            "chart_min_soc": json.dumps(chart_min_soc),
            "chart_note": chart_note,
            "chart_freq_labels": json.dumps(chart_freq_labels),
            "chart_freq_counts": json.dumps(chart_freq_counts),
        })

    except requests.exceptions.ConnectionError as e:
        logger.warning("low_soc_report: connection error: %s", e)
        context["error"] = "No data found."
    except requests.exceptions.Timeout as e:
        logger.warning("low_soc_report: timeout: %s", e)
        context["error"] = "No data found. Please try again."
    except requests.exceptions.HTTPError as e:
        logger.warning("low_soc_report: HTTP error: %s", e)
        context["error"] = "No data found."
    except (ValueError, KeyError) as e:
        logger.warning("low_soc_report: unexpected response format: %s", e)
        context["error"] = "No data found."
    except Exception as e:
        logger.exception("low_soc_report: unexpected error: %s", e)
        context["error"] = "No data found."

    return render(request, "reports/low_soc_report.html", context)


def _epoch_ms_to_ist_str(ts):
    """Convert epoch milliseconds to a human-readable IST string."""
    try:
        if ts is None:
            return None
        return datetime.fromtimestamp(int(ts) / 1000, IST).strftime("%d %b %Y, %I:%M %p")
    except (ValueError, TypeError, OSError):
        return None


def _format_span(first_ms, last_ms):
    """Format the span between two epoch-ms timestamps as e.g. '1h 30m' / '12m'."""
    try:
        if first_ms is None or last_ms is None:
            return "-"
        secs = max(0, int((int(last_ms) - int(first_ms)) / 1000))
        if secs < 60:
            return f"{secs}s"
        mins = secs // 60
        if mins < 60:
            return f"{mins}m"
        hours = mins // 60
        rem = mins % 60
        return f"{hours}h {rem}m" if rem else f"{hours}h"
    except (ValueError, TypeError):
        return "-"


@login_required
def low_soc_live_api(request):
    """
    Aggregate live SOCLow alerts (last 24h) per vehicle.

    The livealerts feed repeats a record every ~30 min while a vehicle is still in
    a low-SOC state, so a vehicle may appear multiple times. We collapse to one
    entry per vehicle holding the minimum SOC, an alert count, and a time-ordered
    timeline of every individual event.
    """
    spv = request.session.get("selected_project", "ULTRATECH")
    mapped_vendors = VENDOR_SPV_LIST.get(spv, [])
    vendor = (mapped_vendors[0] if mapped_vendors else "").strip().lower()

    try:
        params = {"vendor": vendor, "spv": spv, "rule": "SOCLow"}
        headers = {"x-api-key": settings.PROCESSED_API_TOKEN}
        resp = requests.get(LIVE_ALERTS_API_URL, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        raw_rows = resp.json().get("data", [])

        vehicles = {}
        for item in raw_rows:
            reg = item.get("registration_number")
            if not reg:
                continue
            inner = item.get("data") or {}
            telemetry = inner.get("data") or {}

            soc = telemetry.get("soc")
            try:
                soc = round(float(soc), 1) if soc is not None else None
            except (ValueError, TypeError):
                soc = None

            ts = telemetry.get("timestamp")
            if ts is None:
                ts = item.get("triggered_at")
            if ts is None:
                ts = item.get("received_at")
            try:
                ts = int(ts) if ts is not None else None
            except (ValueError, TypeError):
                ts = None

            entry = vehicles.setdefault(reg, {
                "registration_number": reg,
                "spv": item.get("spv") or spv,
                "count": 0,
                "value": None,
                "_first_ms": None,
                "_last_ms": None,
                "events": [],
            })
            entry["count"] += 1
            if soc is not None and (entry["value"] is None or soc < entry["value"]):
                entry["value"] = soc
            if ts is not None:
                entry["_first_ms"] = ts if entry["_first_ms"] is None else min(entry["_first_ms"], ts)
                entry["_last_ms"] = ts if entry["_last_ms"] is None else max(entry["_last_ms"], ts)
            entry["events"].append({
                "ts": ts,
                "time": _epoch_ms_to_ist_str(ts),
                "value": soc,
                "message": inner.get("message") or "",
            })

        result = []
        for entry in vehicles.values():
            entry["events"].sort(key=lambda e: e["ts"] if e["ts"] is not None else 0)
            val = entry["value"]
            severity = "critical" if (val is not None and val <= 10) else ("warning" if (val is not None and val <= 20) else "normal")
            result.append({
                "registration_number": entry["registration_number"],
                "spv": entry["spv"],
                "count": entry["count"],
                "value": val,
                "severity": severity,
                "first_time": _epoch_ms_to_ist_str(entry["_first_ms"]),
                "last_time": _epoch_ms_to_ist_str(entry["_last_ms"]),
                "duration": _format_span(entry["_first_ms"], entry["_last_ms"]),
                "first_ts": entry["_first_ms"],
                "last_ts": entry["_last_ms"],
                "duration_secs": (max(0, int((entry["_last_ms"] - entry["_first_ms"]) / 1000))
                                  if entry["_first_ms"] is not None and entry["_last_ms"] is not None else None),
                "events": [{"time": e["time"], "value": e["value"], "message": e["message"]} for e in entry["events"]],
            })

        # Lowest SOC first (most severe at top)
        result.sort(key=lambda r: r["value"] if r["value"] is not None else 999)

        socs = [r["value"] for r in result if r["value"] is not None]
        return JsonResponse({
            "success": True,
            "metric": "soc",
            "vehicles": result,
            "critical_count": sum(1 for r in result if r["severity"] == "critical"),
            "fleet_value": min(socs) if socs else None,
            "total_vehicles": len(result),
            "total_events": sum(r["count"] for r in result),
        })

    except requests.exceptions.RequestException as e:
        logger.warning("low_soc_live_api: request to livealerts API failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("low_soc_live_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)


def _live_obd_soc_severity(val):
    if val is None:
        return "normal"
    if val <= 10:
        return "critical"
    if val <= 20:
        return "warning"
    return "normal"


@login_required
def low_soc_live_obd_api(request):
    """
    Live low-SOC vehicles from the TWINS latest_points_obd feed.

    Separate from low_soc_live_api (which serves the existing "Last 24 hrs"
    livealerts card). Vehicles whose latest reading drops to 20 % SOC or below are
    kept for one hour (see dashboard.services.live_obd_service), giving a rolling
    last-hour view. The frontend polls this every 5 minutes.
    """
    spv = request.session.get("selected_project", "ULTRATECH")
    mapped_vendors = VENDOR_SPV_LIST.get(spv, [])
    vendor = (mapped_vendors[0] if mapped_vendors else "intangles").strip().lower()

    try:
        payload = compute_live_alerts(
            spv, vendor,
            metric="soc",
            threshold=20,
            mode="low",
            value_fn=extract_min_soc,
            severity_fn=_live_obd_soc_severity,
            snapshot_only_qualifying=True,  # never plot a vehicle above 20 %
        )
        return JsonResponse(payload)
    except requests.exceptions.RequestException as e:
        logger.warning("low_soc_live_obd_api: request failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("low_soc_live_obd_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)