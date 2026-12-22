import os
import requests
import json
import csv
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings

from dashboard.spv_registry import config_for
from vehicle.alarm_types import alarm_label
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

SOC_JUMP_DROP_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/soc-jump-drop"

IST = ZoneInfo("Asia/Kolkata")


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
    et = str(event_type_str).upper()
    if "JUMP" in et or "INCREASE" in et:
        return "JUMP"
    if "DROP" in et or "DECREASE" in et:
        return "DROP"
    return "UNKNOWN"


def filter_sensor_errors(rows):
    """
    Remove rows that are likely sensor errors:
    A row is a sensor error if another row exists for the same vehicle
    with the same time_before truncated to the minute.
    """
    seen = set()
    filtered = []
    for row in rows:
        reg = row.get("registration_number", "")
        raw_before = row.get("_raw_time_before")
        if raw_before:
            dt = parse_dt(raw_before)
            if dt:
                minute_bucket = dt.strftime("%Y-%m-%d %H:%M")
                key = (reg, minute_bucket)
                if key in seen:
                    continue
                seen.add(key)
        filtered.append(row)
    return filtered


def fetch_soc_data(params, timeout=15):
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}
    response = requests.get(SOC_JUMP_DROP_API_URL, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.json()


def fetch_all_pages(params, timeout=15):
    """Fetch all pages using cursor-based pagination, return flat list of rows."""
    all_rows = []
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}

    response = requests.get(SOC_JUMP_DROP_API_URL, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    all_rows.extend(data.get("data", []))

    pagination = data.get("pagination", {})
    while pagination.get("has_next") and pagination.get("next_cursor"):
        cursor_params = {**params, "cursor": pagination["next_cursor"]}
        resp = requests.get(SOC_JUMP_DROP_API_URL, params=cursor_params, headers=headers, timeout=timeout)
        resp.raise_for_status()
        page_data = resp.json()
        all_rows.extend(page_data.get("data", []))
        pagination = page_data.get("pagination", {})

    return all_rows, data


def build_chart_data(rows):
    """Build all chart data from rows (already sensor-error-filtered)."""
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

    sorted_rows = sorted(
        [r for r in rows if r.get("soc_change") is not None],
        key=lambda r: abs(float(r["soc_change"])),
        reverse=True
    )

    chart_change_labels = [
        r.get("time_before", "").split(",")[0] if r.get("time_before") else ""
        for r in sorted_rows
    ]
    chart_change_reg_numbers = [r.get("registration_number", "N/A") for r in sorted_rows]
    chart_change_full_times = [r.get("time_before", "") for r in sorted_rows]
    chart_change_values = [abs(float(r["soc_change"])) for r in sorted_rows]
    chart_change_event_classes = [r.get("event_class", "UNKNOWN") for r in sorted_rows]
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


def fetch_intervention_logs_by_vehicle(start_date_str, end_date_str):
    """
    Fetch battery intervention logs for all vehicles in a date range.
    Returns a dict: { registration_number: [ {issue_id, issue, solution, severity, date, ...}, ... ] }
    """
    try:
        from datetime import date as date_cls
        start = date_cls.fromisoformat(start_date_str) if start_date_str else None
        end = date_cls.fromisoformat(end_date_str) if end_date_str else None
        qs = BatteryInterventionLog.objects.all()
        if start:
            qs = qs.filter(issue_reported_date__gte=start)
        if end:
            qs = qs.filter(issue_reported_date__lte=end)
        qs = qs.values(
            'vehicle_number', 'issue_id', 'issue_reported_date', 'issue_resolved_date',
            'issue', 'severity', 'alarm_type', 'status', 'cause', 'solution',
            'observation', 'preventive_measures', 'depot', 'project_depot',
            'vehicle_model', 'resolved_by', 'downtime_hours', 'remarks',
        ).order_by('vehicle_number', 'issue_reported_date')

        result = defaultdict(list)
        for log in qs:
            result[log['vehicle_number']].append({
                'issue_id': log['issue_id'],
                'date': log['issue_reported_date'].isoformat() if log.get('issue_reported_date') else None,
                'resolved_date': log['issue_resolved_date'].isoformat() if log.get('issue_resolved_date') else None,
                'issue': log['issue'] or '',
                'severity': log['severity'] or '',
                'alarm_type': log['alarm_type'] or '',
                'alarm_type_label': alarm_label(log['alarm_type']),
                'status': log['status'] or '',
                'cause': log['cause'] or '',
                'solution': log['solution'] or '',
                'observation': log['observation'] or '',
                'preventive_measures': log['preventive_measures'] or '',
                'depot': log['depot'] or '',
                'project_depot': log['project_depot'] or '',
                'vehicle_model': log['vehicle_model'] or '',
                'resolved_by': log['resolved_by'] or '',
                'downtime_hours': log['downtime_hours'],
                'remarks': log['remarks'] or '',
            })
        return dict(result)
    except Exception:
        return {}


@login_required
def vehicle_soc_jumps_and_drops(request):
    spv = request.session.get("selected_project", "ULTRATECH")
    config = config_for(spv)
    vendor = (config and config.soc_jumps_vendor) or "intangles"
    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()
    registration_number = request.GET.get("registration_number", "").strip()
    event_type = request.GET.get("event_type", "").strip()
    export_csv = request.GET.get("export_csv", "")

    context = {
        "vendor": vendor,
        "start_date": start_date,
        "end_date": end_date,
        "registration_number": registration_number,
        "spv": spv,
        "event_type": event_type,
        "data": [],
        "total": 0,
        "filtered_total": 0,
        "error": None,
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
        "chart_change_full_times": json.dumps([]),
        "chart_change_event_classes": json.dumps([]),
        "chart_change_reg_numbers": json.dumps([]),
        "intervention_logs_by_vehicle": json.dumps({}),
    }

    if not spv:
        return render(request, "vehicle/vehicle_soc_jumps_and_drops.html", context)

    try:
        params = {"vendor": vendor, "spv": spv}
        if registration_number:
            params["registration_number"] = registration_number
        if event_type:
            params["event_type"] = event_type
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date

        # Fetch all rows via cursor pagination
        all_rows, first_response = fetch_all_pages(params)

        # Stash raw timestamps BEFORE any conversion (needed for sensor dedup)
        for row in all_rows:
            row["_raw_time_before"] = row.get("time_before")
            row["_raw_time_after"] = row.get("time_after")

        # Filter sensor errors
        all_rows = filter_sensor_errors(all_rows)

        # Enrich each row
        for row in all_rows:
            row["time_before"] = to_ist(row.get("time_before"))
            row["time_after"] = to_ist(row.get("time_after"))
            row["gps_time_before"] = to_ist(row.get("gps_time_before"))
            row["gps_time_after"] = to_ist(row.get("gps_time_after"))
            if row.get("soc_change") is not None:
                try:
                    row["soc_change"] = round(float(row["soc_change"]), 1)
                except (ValueError, TypeError):
                    pass
            if row.get("soc_before") is not None:
                try:
                    row["soc_before"] = round(float(row["soc_before"]), 1)
                except (ValueError, TypeError):
                    pass
            if row.get("soc_after") is not None:
                try:
                    row["soc_after"] = round(float(row["soc_after"]), 1)
                except (ValueError, TypeError):
                    pass
            row["event_class"] = classify_event(row.get("event_type", ""))
            row.pop("_raw_time_before", None)
            row.pop("_raw_time_after", None)

        # CSV export
        if export_csv and all_rows:
            http_response = HttpResponse(content_type="text/csv")
            safe_spv = _safe_filename_part(spv)
            safe_vendor = _safe_filename_part(vendor)
            safe_start = _safe_filename_part(start_date or "default")
            safe_end = _safe_filename_part(end_date or "default")
            filename = f"soc_jump_drop_{safe_spv}_{safe_vendor}_{safe_start}_to_{safe_end}.csv"
            http_response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(http_response)
            writer.writerow([
                "Registration", "SPV", "Event Type", "Event Class",
                "SOC Before (%)", "SOC After (%)", "SOC Change (%)",
                "Time Before (IST)", "Time After (IST)", "Time Delta (seconds)"
            ])
            for row in all_rows:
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
            return http_response

        # Stats
        filtered_total = len(all_rows)
        most_affected = "--"
        avg_soc_change = "--"
        jump_events = 0
        drop_events = 0

        if all_rows:
            reg_counts = Counter(
                r["registration_number"] for r in all_rows if r.get("registration_number")
            )
            if reg_counts:
                most_affected = reg_counts.most_common(1)[0][0]

            jump_events = sum(1 for r in all_rows if r.get("event_class") == "JUMP")
            drop_events = sum(1 for r in all_rows if r.get("event_class") == "DROP")

            change_values = [
                abs(float(r["soc_change"]))
                for r in all_rows if r.get("soc_change") is not None
            ]
            if change_values:
                avg_soc_change = f"{sum(change_values) / len(change_values):.1f}"

        # Build chart data
        (
            chart_reg_labels, chart_jump_counts, chart_drop_counts,
            chart_change_labels, chart_change_values, chart_change_full_times,
            chart_change_event_classes, chart_change_colors, chart_change_border_colors,
            chart_change_reg_numbers,
        ) = build_chart_data(all_rows)

        context.update({
            "data": all_rows,
            "total": filtered_total,
            "filtered_total": filtered_total,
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
            "intervention_logs_by_vehicle": json.dumps(
                fetch_intervention_logs_by_vehicle(start_date, end_date)
            ),
        })

    except requests.exceptions.ConnectionError:
        context["error"] = "Could not connect to the API. Make sure the local server is running."
    except requests.exceptions.Timeout:
        context["error"] = "API request timed out after 15 seconds. Please try again."
    except requests.exceptions.HTTPError as e:
        status_code = e.response.status_code if e.response else "unknown"
        error_detail = ""
        try:
            if e.response and e.response.text:
                error_detail = f" Details: {e.response.text[:200]}"
        except Exception:
            pass
        context["error"] = f"API returned HTTP {status_code}. Please check your filters.{error_detail}"
    except (ValueError, KeyError) as e:
        context["error"] = f"Unexpected response format from API: {str(e)}"
    except Exception as e:
        context["error"] = f"An unexpected error occurred: {str(e)}"

    return render(request, "vehicle/vehicle_soc_jumps_and_drops.html", context)