import os
import requests
import json
import csv
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.http import HttpResponse, JsonResponse

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings

from vehicle.vendor_spv_list import SPV_VENDOR_MAP
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

HIGH_TEMP_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/high-temperature"

IST = ZoneInfo("Asia/Kolkata")


def _safe_filename_part(value: str) -> str:
    value = (value or "").strip()
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value)
    return value.strip("_") or "na"


def get_max_temp(row):
    """
    Extract the true maximum temperature across ALL available temperature fields:
    max_temperature, max_temp_pack_a, max_temp_pack_b, max_temp_pack_c.
    Returns the highest value found, or None if no data available.
    """
    candidates = []

    for field in ("max_temperature", "max_temp_pack_a", "max_temp_pack_b", "max_temp_pack_c"):
        val = row.get(field)
        if val is not None and val != "null" and val != "":
            try:
                candidates.append(float(val))
            except (ValueError, TypeError):
                pass

    return round(max(candidates), 1) if candidates else None


def get_min_temp(row):
    """Return overall minimum temperature across all packs."""
    pack_mins = []
    for pack in ("a", "b", "c"):
        val = row.get(f"min_temp_pack_{pack}")
        # Handle both None and string "null"
        if val is not None and val != "null" and val != "":
            try:
                pack_mins.append(float(val))
            except (ValueError, TypeError):
                pass

    if pack_mins:
        return round(min(pack_mins), 1)

    # Single pack fallback
    val = row.get("min_temperature")
    # Handle both None and string "null"
    if val is not None and val != "null" and val != "":
        try:
            return round(float(val), 1)
        except (ValueError, TypeError):
            pass

    return None


def temp_severity(temp):
    """Return a severity label based on temperature."""
    if temp is None:
        return "unknown"
    if temp >= 40:
        return "critical"
    if temp >= 35:
        return "warning"
    return "normal"


def fetch_intervention_logs_for_vehicle(registration_number, start_date, end_date):
    """
    Fetch battery intervention logs for a vehicle within a date range.
    Returns full issue details for history chart hover/click modal.
    """
    try:
        logs = BatteryInterventionLog.objects.filter(
            vehicle_number=registration_number,
            issue_reported_date__gte=start_date,
            issue_reported_date__lte=end_date
        ).values(
            'issue_id',
            'issue_reported_date',
            'issue_resolved_date',
            'issue',
            'severity',
            'alarm_type',
            'status',
            'cause',
            'solution',
            'observation',
            'preventive_measures',
            'depot',
            'project_depot',
            'vehicle_model',
            'resolved_by',
            'downtime_hours',
            'remarks',
        ).order_by('issue_reported_date')

        intervention_data = []
        for log in logs:
            intervention_data.append({
                'date': log['issue_reported_date'].isoformat(),
                'resolved_date': log['issue_resolved_date'].isoformat() if log.get('issue_resolved_date') else None,
                'issue_id': log['issue_id'],
                'issue': log['issue'] or 'No description',
                'severity': log['severity'],
                'alarm_type': log['alarm_type'],
                'status': log.get('status'),
                'cause': log.get('cause') or '',
                'solution': log.get('solution') or '',
                'observation': log.get('observation') or '',
                'preventive_measures': log.get('preventive_measures') or '',
                'depot': log.get('depot') or '',
                'project_depot': log.get('project_depot') or '',
                'vehicle_model': log.get('vehicle_model') or '',
                'resolved_by': log.get('resolved_by') or '',
                'downtime_hours': log.get('downtime_hours'),
                'remarks': log.get('remarks') or '',
            })
        return intervention_data
    except Exception:
        return []


@login_required
def vehicle_fleet_high_temperature(request):
    date_filter = request.GET.get("date", "").strip()
    spv = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, 'intangles')  # Get vendor from SPV mapping
    export_csv = request.GET.get("export_csv", "")

    # Resolve battery detail URL - derive from current path (most reliable)
    # e.g. /nagpur/vehicle/fleet-high-temperature/ → /nagpur/battery/temp-vs-soc/
    current_path = request.path
    battery_url = re.sub(r'/vehicle/.*$', '/battery/temp-vs-soc/', current_path)

    context = {
        "vendor": vendor,
        "date_filter": date_filter,
        "spv": spv,
        "data": [],
        "total": 0,
        "error": None,
        "battery_detail_url": battery_url,
        "stats": {
            "total_vehicles": "--",
            "max_temp": "--",
            "avg_max_temp": "--",
            "critical_count": "--",
        },
        "chart_labels": json.dumps([]),
        "chart_max_temps": json.dumps([]),
        "chart_severity_colors": json.dumps([]),
        "chart_dates": json.dumps([]),
    }

    try:
        params = {"vendor": vendor, "spv": spv}
        if date_filter:
            params["start_date"] = date_filter
            params["end_date"] = date_filter

        headers = {"x-api-key": settings.PROCESSED_API_TOKEN}

        print(f"DEBUG: Fetching high temperature data with params: {params}")  # Debug log

        response = requests.get(HIGH_TEMP_API_URL, params=params, headers=headers, timeout=15)

        response.raise_for_status()
        api_data = response.json()

        all_rows = api_data.get("data", [])

        # Cursor-based pagination
        pagination = api_data.get("pagination", {})
        while pagination.get("has_next") and pagination.get("next_cursor"):
            cursor_params = {**params, "cursor": pagination["next_cursor"]}
            pg_resp = requests.get(HIGH_TEMP_API_URL, params=cursor_params, headers=headers, timeout=15)
            pg_resp.raise_for_status()
            pg_data = pg_resp.json()
            all_rows.extend(pg_data.get("data", []))
            pagination = pg_data.get("pagination", {})

        # Enrich rows with computed temperature fields
        enriched = []
        for row in all_rows:
            max_t = get_max_temp(row)
            min_t = get_min_temp(row)
            row["computed_max_temp"] = max_t
            row["computed_min_temp"] = min_t
            row["severity"] = temp_severity(max_t)
            # Map dt -> date for template compatibility
            if "date" not in row and "dt" in row:
                row["date"] = row["dt"]
            enriched.append(row)

        # Sort all rows by max temp descending
        enriched.sort(key=lambda r: r["computed_max_temp"] if r["computed_max_temp"] is not None else -1, reverse=True)

        # Filter to only rows with temperature data for chart
        rows_with_temp = [r for r in enriched if r["computed_max_temp"] is not None]

        # CSV export
        if export_csv and enriched:
            http_response = HttpResponse(content_type="text/csv")
            depot = _safe_filename_part(spv)
            vendor_part = _safe_filename_part(vendor)
            date_part = _safe_filename_part(date_filter or "all")
            filename = f"high_temp_report_{depot}_{vendor_part}_{date_part}.csv"
            http_response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(http_response)
            writer.writerow([
                "Registration", "SPV", "Vendor", "Date", "Source",
                "Max Temp (°C)", "Min Temp (°C)", "Severity",
                "High Temp Readings Count", "High Temp Duration", "Status",
            ])
            for row in enriched:
                writer.writerow([
                    row.get("registration_number", ""),
                    row.get("spv", ""),
                    row.get("vendor", ""),
                    row.get("date", ""),
                    row.get("source", ""),
                    row.get("computed_max_temp", ""),
                    row.get("computed_min_temp", ""),
                    row.get("severity", ""),
                    row.get("high_temp_readings_count", ""),
                    row.get("high_temp_duration", ""),
                    row.get("status", ""),
                ])
            return http_response

        # Stats
        total_vehicles = len(enriched)
        temps = [r["computed_max_temp"] for r in enriched if r["computed_max_temp"] is not None]
        overall_max = max(temps) if temps else None
        avg_max = round(sum(temps) / len(temps), 1) if temps else None
        critical_count = sum(1 for r in enriched if r["severity"] == "critical")

        # Chart — all vehicles sorted by max temp descending (already sorted above)
        chart_rows = rows_with_temp  # no limit
        chart_labels = [r.get("registration_number", "") for r in chart_rows]
        chart_max_temps = [r["computed_max_temp"] for r in chart_rows]
        chart_dates = [r.get("date", "") for r in chart_rows]

        # Color per bar based on severity
        def bar_color(t):
            if t is None:
                return "rgba(156,163,175,0.7)"
            if t >= 40:
                return "rgba(220,38,38,0.8)"
            if t >= 35:
                return "rgba(217,119,6,0.8)"
            return "rgba(34,197,94,0.8)"

        chart_severity_colors = [bar_color(t) for t in chart_max_temps]

        context.update({
            "data": enriched,
            "total": total_vehicles,
            "stats": {
                "total_vehicles": total_vehicles,
                "max_temp": f"{overall_max} °C" if overall_max is not None else "--",
                "avg_max_temp": f"{avg_max} °C" if avg_max is not None else "--",
                "critical_count": critical_count,
            },
            "chart_labels": json.dumps(chart_labels),
            "chart_max_temps": json.dumps(chart_max_temps),
            "chart_severity_colors": json.dumps(chart_severity_colors),
            "chart_dates": json.dumps(chart_dates),
        })

    except requests.exceptions.ConnectionError:
        context["error"] = (
            "Could not connect to the API. "
            "Make sure the local server is running on port 9099."
        )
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

    return render(request, "vehicle/vehicle_fleet_high_temperature.html", context)


@login_required
def vehicle_temp_history_api(request):
    """
    API endpoint to get 30-day temperature history for a single vehicle.
    """
    reg = request.GET.get("registration_number", "").strip().upper()
    spv = request.GET.get("spv", "").strip().upper() or request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, 'intangles')

    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    # Calculate date range (last 30 days)
    end_date = datetime.now(IST).date()
    start_date = end_date - timedelta(days=30)

    try:
        params = {
            "vendor": vendor,
            "spv": spv,
            "registration_number": reg,
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
        }

        headers = {"x-api-key": settings.PROCESSED_API_TOKEN}
        response = requests.get(HIGH_TEMP_API_URL, params=params, headers=headers, timeout=15)
        response.raise_for_status()
        api_data = response.json()

        all_rows = api_data.get("data", [])

        # Pagination
        pagination = api_data.get("pagination", {})
        while pagination.get("has_next") and pagination.get("next_cursor"):
            cursor_params = {**params, "cursor": pagination["next_cursor"]}
            pg_resp = requests.get(HIGH_TEMP_API_URL, params=cursor_params, headers=headers, timeout=15)
            pg_resp.raise_for_status()
            pg_data = pg_resp.json()
            all_rows.extend(pg_data.get("data", []))
            pagination = pg_data.get("pagination", {})

        # Process and sort by date
        history = []
        for row in all_rows:
            dt = row.get("date") or row.get("dt")
            max_t = get_max_temp(row)
            if dt and max_t is not None:
                history.append({"date": dt, "max_temp": max_t})

        # Sort by date ascending
        history.sort(key=lambda x: x["date"])

        # Extract for chart
        dates = [h["date"] for h in history]
        temps = [h["max_temp"] for h in history]

        intervention_logs = fetch_intervention_logs_for_vehicle(reg, start_date, end_date)

        return JsonResponse({
            "success": True,
            "registration_number": reg,
            "dates": dates,
            "max_temps": temps,
            "total_days": len(dates),
            "intervention_logs": intervention_logs,
        })

    except requests.exceptions.RequestException as e:
        return JsonResponse({"error": f"API error: {str(e)[:200]}"}, status=500)
    except Exception as e:
        return JsonResponse({"error": f"Unexpected error: {str(e)[:200]}"}, status=500)