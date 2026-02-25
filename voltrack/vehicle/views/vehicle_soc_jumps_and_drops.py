import os
import requests
import json
import csv
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings

SOC_JUMP_DROP_API_URL = f"{settings.PROCESSED_API_BASE_URL}/soc-jump-drop"

IST = ZoneInfo("Asia/Kolkata")


def to_ist(dt_str):
    if not dt_str:
        return "-"
    try:
        dt = datetime.fromisoformat(str(dt_str))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        dt_ist = dt.astimezone(IST)
        return dt_ist.strftime("%d %b %Y, %I:%M %p")
    except Exception:
        return str(dt_str)


def parse_dt(dt_str):
    """Parse a datetime string to a naive UTC datetime, or None on failure."""
    if not dt_str:
        return None
    try:
        dt = datetime.fromisoformat(str(dt_str))
        if dt.tzinfo is not None:
            dt = dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        return dt
    except Exception:
        return None


def classify_event(event_type_str):
    if not event_type_str:
        return "UNKNOWN"
    et = str(event_type_str).lower()
    if "jump" in et or "increase" in et:
        return "JUMP"
    if "drop" in et or "decrease" in et:
        return "DROP"
    return "UNKNOWN"


def filter_sensor_errors(rows):
    """
    Remove rows that are likely sensor errors:
    A row is a sensor error if another row exists for the same vehicle
    with the same time_before truncated to the minute (i.e. duplicate
    readings within the same minute for the same registration number).

    Strategy: for each (registration_number, minute_bucket) group,
    keep only the first occurrence. All subsequent ones within the
    same minute are discarded as sensor duplicates.
    """
    seen = set()
    filtered = []
    for row in rows:
        reg = row.get("registration_number", "")
        raw_before = row.get("_raw_time_before")  # set before to_ist conversion
        if raw_before:
            dt = parse_dt(raw_before)
            if dt:
                # Bucket = vehicle + minute (truncate seconds)
                minute_bucket = dt.strftime("%Y-%m-%d %H:%M")
                key = (reg, minute_bucket)
                if key in seen:
                    continue  # duplicate within same minute — sensor error
                seen.add(key)
        filtered.append(row)
    return filtered


def fetch_soc_data(params, timeout=15):
    header = {'x-api-key': settings.PROCESSED_API_TOKEN}
    response = requests.get(SOC_JUMP_DROP_API_URL, params=params, headers=header, timeout=timeout)
    response.raise_for_status()
    return response.json()


def get_fallback_data(base_filters):
    """
    Walk backwards in 30-day chunks to find the most recent period
    that has data. Once found, return 7 days ending at that last data point.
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
        probe = fetch_soc_data(probe_params)
        if probe.get("total", 0) > 0:
            fallback_end = chunk_end
            fallback_start = fallback_end - timedelta(days=7)
            full_params = {
                **base_filters,
                "start_date": fallback_start.strftime("%Y-%m-%d"),
                "end_date": fallback_end.strftime("%Y-%m-%d"),
                "page": 1,
                "page_size": 50,
            }
            data = fetch_soc_data(full_params)
            if data.get("total", 0) > 0:
                return (
                    data,
                    fallback_start.strftime("%Y-%m-%d"),
                    fallback_end.strftime("%Y-%m-%d"),
                )
            full_params["start_date"] = chunk_start.strftime("%Y-%m-%d")
            full_params["end_date"] = chunk_end.strftime("%Y-%m-%d")
            data = fetch_soc_data(full_params)
            return (
                data,
                chunk_start.strftime("%Y-%m-%d"),
                chunk_end.strftime("%Y-%m-%d"),
            )
    return None, None, None


def build_chart_data(rows):
    """
    Build all chart data from rows (already sensor-error-filtered).
    """
    # Chart 1 — all vehicles jump/drop counts descending
    vehicle_event_counts = defaultdict(lambda: {"JUMP": 0, "DROP": 0})
    for r in rows:
        reg = r.get("registration_number", "")
        ec = r.get("event_class", "UNKNOWN")
        if reg and ec in ("JUMP", "DROP"):
            vehicle_event_counts[reg][ec] += 1

    sorted_vehicles = sorted(
        vehicle_event_counts.items(),
        key=lambda x: x[1]["JUMP"] + x[1]["DROP"],
        reverse=True
    )

    chart_reg_labels = [v[0] for v in sorted_vehicles]
    chart_jump_counts = [v[1]["JUMP"] for v in sorted_vehicles]
    chart_drop_counts = [v[1]["DROP"] for v in sorted_vehicles]

    # Chart 2 — all rows sorted by abs soc_change descending
    sorted_rows = sorted(
        [r for r in rows if r.get("soc_change") is not None],
        key=lambda r: abs(float(r["soc_change"])),
        reverse=True
    )

    chart_change_labels = [
        r.get("time_before", "").split(",")[0] if r.get("time_before") else ""
        for r in sorted_rows
    ]
    chart_change_reg_numbers = [
        r.get("registration_number", "N/A") for r in sorted_rows
    ]
    chart_change_full_times = [
        r.get("time_before", "") for r in sorted_rows
    ]
    chart_change_values = [abs(float(r["soc_change"])) for r in sorted_rows]
    chart_change_event_classes = [
        r.get("event_class", "UNKNOWN") for r in sorted_rows
    ]
    chart_change_colors = [
        "rgba(234, 179, 8, 0.7)" if r.get("event_class") == "JUMP"
        else "rgba(239, 68, 68, 0.7)"
        for r in sorted_rows
    ]
    chart_change_border_colors = [
        "rgba(234, 179, 8, 1)" if r.get("event_class") == "JUMP"
        else "rgba(239, 68, 68, 1)"
        for r in sorted_rows
    ]

    return (
        chart_reg_labels, chart_jump_counts, chart_drop_counts,
        chart_change_labels, chart_change_values, chart_change_full_times,
        chart_change_event_classes, chart_change_colors, chart_change_border_colors,
        chart_change_reg_numbers,
    )


@login_required
def vehicle_soc_jumps_and_drops(request):
    vendor = request.GET.get("vendor", "").strip()
    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()
    registration_number = request.GET.get("registration_number", "").strip()
    spv = request.session.get("selected_project", "ULTRATECH")
    event_type = request.GET.get("event_type", "").strip()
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
        "event_type": event_type,
        "page": page,
        "data": [],
        "total": 0,
        "total_pages": 0,
        "error": None,
        "fallback_notice": None,
        "fallback_start": None,
        "fallback_end": None,
        "stats": {
            "total_events": "--",
            "jump_events": "--",
            "drop_events": "--",
            "most_affected": "--",
            "avg_soc_change": "--",
        },
        "chart_reg_labels": json.dumps([]),
        "chart_jump_counts": json.dumps([]),
        "chart_drop_counts": json.dumps([]),
        "chart_change_labels": json.dumps([]),
        "chart_change_values": json.dumps([]),
        "chart_change_colors": json.dumps([]),
        "chart_change_border_colors": json.dumps([]),
    }

    if not vendor:
        return render(request, "vehicle/vehicle_soc_jumps_and_drops.html", context)

    try:
        base_filters = {"vendor": vendor, "spv": spv}
        if registration_number:
            base_filters["registration_number"] = registration_number
        if event_type:
            base_filters["event_type"] = event_type

        initial_params = {
            **base_filters,
            "page": 1,
            "page_size": 50,
        }
        if start_date:
            initial_params["start_date"] = start_date
        if end_date:
            initial_params["end_date"] = end_date

        initial_data = fetch_soc_data(initial_params)
        total = initial_data.get("total", 0)
        total_pages = initial_data.get("total_pages", 0)
        page_size = initial_data.get("page_size", 100)
        fallback_notice = None
        fallback_start = None
        fallback_end = None

        # Fallback: if no data and no explicit dates given
        if total == 0 and not start_date and not end_date:
            fallback_data, fb_start, fb_end = get_fallback_data(base_filters)
            if fallback_data and fallback_data.get("total", 0) > 0:
                initial_data = fallback_data
                total = fallback_data.get("total", 0)
                total_pages = fallback_data.get("total_pages", 0)
                page_size = fallback_data.get("page_size", 100)
                fallback_start = fb_start
                fallback_end = fb_end
                fallback_notice = True
                context["start_date"] = fb_start
                context["end_date"] = fb_end

        # Fetch current page rows
        if page == 1:
            rows = initial_data.get("data", [])
        else:
            page_params = {**initial_params, "page": page, "page_size": page_size}
            rows = fetch_soc_data(page_params).get("data", [])

        # ── Stash raw timestamps BEFORE conversion (needed for sensor dedup) ──
        for row in rows:
            row["_raw_time_before"] = row.get("time_before")
            row["_raw_time_after"] = row.get("time_after")

        # ── Filter sensor errors (same vehicle, same minute, multiple events) ──
        rows = filter_sensor_errors(rows)

        # ── Format each row ──
        for row in rows:
            row["time_before"] = to_ist(row.get("time_before"))
            row["time_after"] = to_ist(row.get("time_after"))
            row["gps_time_before"] = to_ist(row.get("gps_time_before"))
            row["gps_time_after"] = to_ist(row.get("gps_time_after"))
            if row.get("soc_change") is not None:
                row["soc_change"] = round(float(row["soc_change"]), 1)
            if row.get("soc_before") is not None:
                row["soc_before"] = round(float(row["soc_before"]), 1)
            if row.get("soc_after") is not None:
                row["soc_after"] = round(float(row["soc_after"]), 1)
            row["event_class"] = classify_event(row.get("event_type", ""))
            # Clean up internal keys before passing to template
            row.pop("_raw_time_before", None)
            row.pop("_raw_time_after", None)

        # CSV export (after filtering)
        if export_csv and rows:
            response = HttpResponse(content_type="text/csv")
            filename = f"soc_jump_drop_{vendor}_{start_date or 'default'}_to_{end_date or 'default'}.csv"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(response)
            writer.writerow([
                "Registration", "SPV", "Event Type", "Event Class",
                "SOC Before (%)", "SOC After (%)", "SOC Change (%)",
                "Time Before (IST)", "Time After (IST)", "Time Delta (seconds)"
            ])
            for row in rows:
                writer.writerow([
                    row.get("registration_number", ""),
                    row.get("spv", ""),
                    row.get("event_type", ""),
                    row.get("event_class", ""),
                    row.get("soc_before", ""),
                    row.get("soc_after", ""),
                    row.get("soc_change", ""),
                    row.get("time_before", ""),
                    row.get("time_after", ""),
                    row.get("time_delta_seconds", ""),
                ])
            return response

        # Summary stats (on filtered rows)
        most_affected = "--"
        avg_soc_change = "--"
        jump_events = 0
        drop_events = 0
        filtered_total = len(rows)

        if rows:
            reg_counts = Counter(
                r["registration_number"] for r in rows if r.get("registration_number")
            )
            if reg_counts:
                most_affected = reg_counts.most_common(1)[0][0]

            jump_events = sum(1 for r in rows if r.get("event_class") == "JUMP")
            drop_events = sum(1 for r in rows if r.get("event_class") == "DROP")

            change_values = [
                abs(float(r["soc_change"]))
                for r in rows if r.get("soc_change") is not None
            ]
            if change_values:
                avg_soc_change = f"{sum(change_values) / len(change_values):.1f}"

        # Build chart data
        (
            chart_reg_labels, chart_jump_counts, chart_drop_counts,
            chart_change_labels, chart_change_values, chart_change_full_times,
            chart_change_event_classes, chart_change_colors, chart_change_border_colors,
            chart_change_reg_numbers,
        ) = build_chart_data(rows)

        context.update({
            "data": rows,
            # Show filtered count in table, original total for reference
            "total": total,
            "filtered_total": filtered_total,
            "total_pages": total_pages,
            "page_size": page_size,
            "fallback_notice": fallback_notice,
            "fallback_start": fallback_start,
            "fallback_end": fallback_end,
            "stats": {
                "total_events": filtered_total,
                "jump_events": jump_events,
                "drop_events": drop_events,
                "most_affected": most_affected,
                "avg_soc_change": avg_soc_change,
            },
            "chart_reg_labels": json.dumps(chart_reg_labels),
            "chart_jump_counts": json.dumps(chart_jump_counts),
            "chart_drop_counts": json.dumps(chart_drop_counts),
            "chart_change_labels": json.dumps(chart_change_labels),
            "chart_change_values": json.dumps(chart_change_values),
            "chart_change_full_times": json.dumps(chart_change_full_times),
            "chart_change_event_classes": json.dumps(chart_change_event_classes),
            "chart_change_colors": json.dumps(chart_change_colors),
            "chart_change_border_colors": json.dumps(chart_change_border_colors),
            "chart_change_reg_numbers": json.dumps(chart_change_reg_numbers),
        })

    except requests.exceptions.ConnectionError:
        context["error"] = "Could not connect to the API. Make sure the local server is running on port 9099."
    except requests.exceptions.Timeout:
        context["error"] = "API request timed out after 15 seconds. Please try again."
    except requests.exceptions.HTTPError as e:
        status_code = e.response.status_code if e.response else "unknown"
        context["error"] = f"API returned HTTP {status_code}. Please check your filters."
    except (ValueError, KeyError) as e:
        context["error"] = f"Unexpected response format from API: {str(e)}"
    except Exception as e:
        context["error"] = f"An unexpected error occurred: {str(e)}"

    return render(request, "vehicle/vehicle_soc_jumps_and_drops.html", context)