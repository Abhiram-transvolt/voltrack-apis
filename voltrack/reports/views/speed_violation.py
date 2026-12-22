import re
import requests
import json
import csv
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.http import HttpResponse, JsonResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings
from dashboard.spv_registry import display_title
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from dashboard.services.live_rule_alerts_service import fetch_live_rule_alerts

import logging

# Same API host as the other analytics pages (VOLTRACK_API_BASE_URL), so dev uses dev and production uses production.
SPEED_VIOLATION_API_URL = f"{(settings.VOLTRACK_API_BASE_URL or '').rstrip('/')}/analytics/speed-violations"

IST = ZoneInfo("Asia/Kolkata")
logger = logging.getLogger(__name__)


@login_required
def speed_violation_live_api(request):
    """
    Last-24h Overspeed alerts from the livealerts feed, aggregated to one row per
    vehicle. Backs the "Live Speed Violations" card on the report page.
    """
    spv = request.session.get("selected_project", "ULTRATECH")
    mapped_vendors = VENDOR_SPV_LIST.get(spv, [])
    vendor = (mapped_vendors[0] if mapped_vendors else "").strip().lower()
    try:
        return JsonResponse(fetch_live_rule_alerts(spv, vendor, "overspeed"))
    except requests.exceptions.RequestException as e:
        logger.warning("speed_violation_live_api: livealerts request failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("speed_violation_live_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)


def _safe_filename_part(value: str) -> str:
    """Sanitize a string for use in filenames."""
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
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p")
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
        total_seconds = int(float(duration_val))
        h = total_seconds // 3600
        m = (total_seconds % 3600) // 60
        s = total_seconds % 60
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        return str(duration_val)


def fetch_speed_data(params, timeout=15):
    headers = {'x-api-key': settings.PROCESSED_API_TOKEN}
    response = requests.get(SPEED_VIOLATION_API_URL, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.json()


def fetch_all_speed_pages(params, timeout=15):
    """Fetch every page of speed-violation data matching params (for CSV export)."""
    page_params = {**params, "page": 1, "page_size": 100}
    first = fetch_speed_data(page_params, timeout=timeout)
    all_rows = list(first.get("data", []))
    total_pages = first.get("total_pages", 0)
    for page_num in range(2, total_pages + 1):
        page_params = {**params, "page": page_num, "page_size": 100}
        all_rows.extend(fetch_speed_data(page_params, timeout=timeout).get("data", []))
    return all_rows


def get_speed_fallback_data(base_filters):
    """
    Walk backwards in 30-day chunks to find the most recent period with data.
    Return a 7-day window ending at the found chunk.
    """
    now = datetime.now()
    for months_back in range(1, 13):
        chunk_end = now - timedelta(days=30 * (months_back - 1))
        chunk_start = now - timedelta(days=30 * months_back)
        probe_params = {
            **base_filters,
            "start_date": chunk_start.strftime("%Y-%m-%d"),
            "end_date": chunk_end.strftime("%Y-%m-%d"),
            "page": 1,
            "page_size": 1,
        }
        probe = fetch_speed_data(probe_params)
        if probe.get("total", 0) > 0:
            fallback_end = chunk_end
            fallback_start = fallback_end - timedelta(days=7)
            full_params = {
                **base_filters,
                "start_date": fallback_start.strftime("%Y-%m-%d"),
                "end_date": fallback_end.strftime("%Y-%m-%d"),
                "page": 1,
                "page_size": 100,
            }
            # print("Fallback to recent data window:", full_params)
            data = fetch_speed_data(full_params)
            if data.get("total", 0) > 0:
                return data, fallback_start.strftime("%Y-%m-%d"), fallback_end.strftime("%Y-%m-%d")
            # Fallback window empty — return full chunk
            full_params["start_date"] = chunk_start.strftime("%Y-%m-%d")
            full_params["end_date"] = chunk_end.strftime("%Y-%m-%d")
            data = fetch_speed_data(full_params)
            return data, chunk_start.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")
    return None, None, None


def build_speed_chart_data(rows):
    """Build chart data from speed violation rows."""
    # Chart 1 — violation count per vehicle (descending)
    vehicle_counts = Counter(r.get("registration_number", "") for r in rows if r.get("registration_number"))
    sorted_vehicles = sorted(vehicle_counts.items(), key=lambda x: x[1], reverse=True)
    chart_reg_labels = [v[0] for v in sorted_vehicles]
    chart_reg_counts = [v[1] for v in sorted_vehicles]

    # Chart 2 — max speed per event (descending)
    sorted_by_speed = sorted(
        [r for r in rows if r.get("max_speed") is not None],
        key=lambda r: float(r["max_speed"]),
        reverse=True
    )
    chart_speed_labels = [r.get("registration_number", "") for r in sorted_by_speed]
    chart_speed_values = [float(r["max_speed"]) for r in sorted_by_speed]
    chart_threshold_values = [
        float(r["speed_threshold"]) if r.get("speed_threshold") is not None else None
        for r in sorted_by_speed
    ]

    return (
        chart_reg_labels, chart_reg_counts,
        chart_speed_labels, chart_speed_values, chart_threshold_values,
    )


@login_required
def speed_violation_report(request):
    selected_project = request.session.get("selected_project", "ULTRATECH")
    
    # Map selected_project to vendor using VENDOR_SPV_LIST
    mapped_vendors = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = (mapped_vendors[0] if mapped_vendors else "").strip().lower()
    
    # Set default date range: Last 3 months
    today = datetime.now().date()
    default_start_date = today - timedelta(days=90)
    
    start_date = request.GET.get("start_date", "").strip() or default_start_date.strftime("%Y-%m-%d")
    end_date = request.GET.get("end_date", "").strip() or today.strftime("%Y-%m-%d")
    registration_number = request.GET.get("registration_number", "").strip()
    spv = selected_project
    page = request.GET.get("page", 1)
    export_csv = request.GET.get("export_csv", "")

    try:
        page = int(page)
        if page < 1:
            page = 1
    except (ValueError, TypeError):
        page = 1

    context = {
        "vendor": vendor,
        "start_date": start_date,
        "end_date": end_date,
        "registration_number": registration_number,
        "spv": spv,
        "page": page,
        "data": [],
        "total": 0,
        "filtered_total": 0,
        "total_pages": 0,
        "error": None,
        "fallback_notice": None,
        "fallback_start": None,
        "fallback_end": None,
        "stats": {
            "total_violations": "--",
            "most_violations": "--",
            "avg_max_speed": "--",
            "highest_speed": "--",
            "highest_speed_vehicle": "--",
        },
        "chart_reg_labels": json.dumps([]),
        "chart_reg_counts": json.dumps([]),
        "chart_speed_labels": json.dumps([]),
        "chart_speed_values": json.dumps([]),
        "chart_threshold_values": json.dumps([]),
    }

    if not vendor:
        context["error"] = f"No vendor mapping configured for project {selected_project}."
        return render(request, "reports/speed_violation.html", context)

    try:
        print("Fetching speed violation data with filters:", {
            "vendor": vendor, "spv": spv,
            "start_date": start_date, "end_date": end_date, "registration_number": registration_number, "page": page
        })
        base_filters = {"vendor": vendor, "spv": spv}
        if registration_number:
            base_filters["registration_number"] = registration_number

        initial_params = {**base_filters, "page": 1, "page_size": 100}
        if start_date:
            initial_params["start_date"] = start_date
        if end_date:
            initial_params["end_date"] = end_date

        initial_data = fetch_speed_data(initial_params)
        total = initial_data.get("total", 0)
        total_pages = initial_data.get("total_pages", 0)
        page_size = initial_data.get("page_size", 100)
        fallback_notice = fallback_start = fallback_end = None

        # Fallback if no data and no explicit dates
        if total == 0 and not start_date and not end_date:
            fb_data, fb_start, fb_end = get_speed_fallback_data(base_filters)
            if fb_data and fb_data.get("total", 0) > 0:
                initial_data = fb_data
                total = fb_data.get("total", 0)
                total_pages = fb_data.get("total_pages", 0)
                page_size = fb_data.get("page_size", 100)
                fallback_start = fb_start
                fallback_end = fb_end
                fallback_notice = True
                context["start_date"] = fb_start
                context["end_date"] = fb_end

        # CSV export — always export the full filtered dataset (every page),
        # not just whatever page happens to be on screen.
        if export_csv:
            resolved_start = context["start_date"] or start_date
            resolved_end = context["end_date"] or end_date
            csv_params = dict(base_filters)
            if resolved_start:
                csv_params["start_date"] = resolved_start
            if resolved_end:
                csv_params["end_date"] = resolved_end
            all_rows = fetch_all_speed_pages(csv_params)

            response = HttpResponse(content_type="text/csv")
            safe_spv = _safe_filename_part(spv)
            safe_vendor = _safe_filename_part(vendor)
            safe_start = _safe_filename_part(resolved_start or "default")
            safe_end = _safe_filename_part(resolved_end or "default")
            filename = f"speed_violations_{safe_spv}_{safe_vendor}_{safe_start}_to_{safe_end}.csv"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(response)
            writer.writerow([
                "Registration", "SPV", "Vendor",
                "Start Time (IST)", "End Time (IST)", "Duration (HH:MM:SS)",
                "Start Speed (km/h)", "Max Speed (km/h)", "Speed Threshold (km/h)",
                "Max Speed Time (IST)", "Readings Count",
                "Latitude", "Longitude",
            ])
            for row in all_rows:
                writer.writerow([
                    row.get("registration_number", ""),
                    row.get("spv", ""),
                    row.get("vendor", ""),
                    to_ist(row.get("start_time")),
                    to_ist(row.get("end_time")),
                    format_duration(row.get("duration")),
                    round(float(row["start_speed"]), 1) if row.get("start_speed") is not None else "",
                    round(float(row["max_speed"]), 1) if row.get("max_speed") is not None else "",
                    round(float(row["speed_threshold"]), 1) if row.get("speed_threshold") is not None else "",
                    to_ist(row.get("max_speed_time")),
                    row.get("readings_count", ""),
                    row.get("latitude", ""),
                    row.get("longitude", ""),
                ])
            return response

        # Fetch current page
        if page == 1:
            rows = initial_data.get("data", [])
        else:
            page_params = {**initial_params, "page": page, "page_size": page_size}
            rows = fetch_speed_data(page_params).get("data", [])

        # Format each row
        for row in rows:
            row["start_time"] = to_ist(row.get("start_time"))
            row["end_time"] = to_ist(row.get("end_time"))
            row["max_speed_time"] = to_ist(row.get("max_speed_time"))
            row["gps_time"] = to_ist(row.get("gps_time"))
            row["duration"] = format_duration(row.get("duration"))
            if row.get("max_speed") is not None:
                row["max_speed"] = round(float(row["max_speed"]), 1)
            if row.get("start_speed") is not None:
                row["start_speed"] = round(float(row["start_speed"]), 1)
            if row.get("speed_threshold") is not None:
                row["speed_threshold"] = round(float(row["speed_threshold"]), 1)

        filtered_total = len(rows)

        # Summary stats
        most_violations = "--"
        avg_max_speed = "--"
        highest_speed = "--"
        highest_speed_vehicle = "--"

        if rows:
            reg_counts = Counter(r["registration_number"] for r in rows if r.get("registration_number"))
            if reg_counts:
                most_violations = reg_counts.most_common(1)[0][0]

            speed_vals = [float(r["max_speed"]) for r in rows if r.get("max_speed") is not None]
            if speed_vals:
                avg_max_speed = f"{sum(speed_vals) / len(speed_vals):.1f}"
                highest_speed = f"{max(speed_vals):.1f}"
                # Vehicle with the single highest speed reading
                top_row = max(rows, key=lambda r: float(r["max_speed"]) if r.get("max_speed") is not None else 0)
                highest_speed_vehicle = top_row.get("registration_number", "--")

        (
            chart_reg_labels, chart_reg_counts,
            chart_speed_labels, chart_speed_values, chart_threshold_values,
        ) = build_speed_chart_data(rows)

        context.update({
            "data": rows,
            "total": total,
            "filtered_total": filtered_total,
            "total_pages": total_pages,
            "page_size": page_size,
            "fallback_notice": fallback_notice,
            "fallback_start": fallback_start,
            "fallback_end": fallback_end,
            "stats": {
                "total_violations": filtered_total,
                "most_violations": most_violations,
                "avg_max_speed": avg_max_speed,
                "highest_speed": highest_speed,
                "highest_speed_vehicle": highest_speed_vehicle,
            },
            "chart_reg_labels": json.dumps(chart_reg_labels),
            "chart_reg_counts": json.dumps(chart_reg_counts),
            "chart_speed_labels": json.dumps(chart_speed_labels),
            "chart_speed_values": json.dumps(chart_speed_values),
            "chart_threshold_values": json.dumps(chart_threshold_values),
        })

    except requests.exceptions.ConnectionError:
        context["error"] = "Could not connect to the API. Make sure the local server is running on port 9099."
    except requests.exceptions.Timeout:
        context["error"] = "API request timed out after 15 seconds. Please try again."
    except requests.exceptions.HTTPError as e:
        # A Response is falsy for 4xx/5xx, so test `is not None`, not truthiness.
        response = e.response
        status_code = response.status_code if response is not None else "unknown"
        try:
            reason = str(response.json().get("detail", "")) if response is not None else ""
        except ValueError:
            reason = ""
        if "not supported" in reason.lower():
            context["error"] = f"Speed violation data is not available for {display_title(selected_project)} yet."
        else:
            context["error"] = f"API returned HTTP {status_code}. Please check your filters."
    except (ValueError, KeyError) as e:
        context["error"] = f"Unexpected response format from API: {str(e)}"
    except Exception as e:
        context["error"] = f"An unexpected error occurred: {str(e)}"

    return render(request, "reports/speed_violation.html", context)