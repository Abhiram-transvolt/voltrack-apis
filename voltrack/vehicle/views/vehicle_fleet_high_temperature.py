import os
import requests
import json
import csv
import re
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from django.http import HttpResponse, JsonResponse

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings

from vehicle.vendor_spv_list import SPV_VENDOR_MAP
from vehicle.alarm_types import alarm_label
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from dashboard.services.live_obd_service import compute_live_alerts, extract_max_temp

logger = logging.getLogger(__name__)

HIGH_TEMP_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/high-temperature"
LIVE_ALERTS_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/livealerts"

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
                'alarm_type_label': alarm_label(log['alarm_type']),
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

    # Default to yesterday's data when no date is chosen; the Live Events dropdown
    # is the only place that shows last-24h / live data.
    yesterday = (datetime.now(IST) - timedelta(days=1)).date().strftime("%Y-%m-%d")
    query_date = date_filter or yesterday

    # Resolve battery detail URL - derive from current path (most reliable)
    # e.g. /nagpur/vehicle/fleet-high-temperature/ → /nagpur/battery/temp-vs-soc/
    current_path = request.path
    battery_url = re.sub(r'/vehicle/.*$', '/battery/temp-vs-soc/', current_path)

    context = {
        "vendor": vendor,
        "date_filter": date_filter,
        "effective_date": query_date,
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
        headers = {"x-api-key": settings.PROCESSED_API_TOKEN}

        # Main page always uses the high-temperature API (all vehicles) for a single
        # day — the chosen date, or yesterday by default. Only the Live Events
        # dropdown (separate endpoint) uses the livealerts feed.
        params = {"vendor": vendor, "spv": spv, "start_date": query_date, "end_date": query_date}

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
            "effective_date": query_date,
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

    except requests.exceptions.ConnectionError as e:
        logger.warning("vehicle_fleet_high_temperature: connection error: %s", e)
        context["error"] = "No data found."
    except requests.exceptions.Timeout as e:
        logger.warning("vehicle_fleet_high_temperature: timeout: %s", e)
        context["error"] = "No data found. Please try again."
    except requests.exceptions.HTTPError as e:
        logger.warning("vehicle_fleet_high_temperature: HTTP error: %s", e)
        context["error"] = "No data found."
    except (ValueError, KeyError) as e:
        logger.warning("vehicle_fleet_high_temperature: unexpected response format: %s", e)
        context["error"] = "No data found."
    except Exception as e:
        logger.exception("vehicle_fleet_high_temperature: unexpected error: %s", e)
        context["error"] = "No data found."

    if export_csv:
        from dashboard.export_safety import download_unavailable
        return download_unavailable(context.get("error"))       # not a silent page reload
    return render(request, "vehicle/vehicle_fleet_high_temperature.html", context)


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
def vehicle_live_high_temp_api(request):
    """
    Aggregate live OverTemperature alerts (last 24h) per vehicle.

    The livealerts feed emits one record when an event triggers and then repeats
    every ~30 min while still active, so a vehicle can appear multiple times. We
    collapse to one entry per vehicle holding the max temperature, an alert count,
    and a time-ordered timeline of every individual event.
    """
    spv = request.GET.get("spv", "").strip() or request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    try:
        params = {"vendor": vendor, "spv": spv, "rule": "OverTemperature"}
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

            temp = telemetry.get("temperature")
            if temp is None:
                # Fall back to highest cell temperature across battery packs
                packs = telemetry.get("battery_packs") or {}
                pack_temps = []
                for pack in packs.values():
                    if isinstance(pack, dict):
                        v = pack.get("cell_temperature_highest")
                        if v is not None:
                            try:
                                pack_temps.append(float(v))
                            except (ValueError, TypeError):
                                pass
                temp = max(pack_temps) if pack_temps else None
            try:
                temp = round(float(temp), 1) if temp is not None else None
            except (ValueError, TypeError):
                temp = None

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
            if temp is not None and (entry["value"] is None or temp > entry["value"]):
                entry["value"] = temp
            if ts is not None:
                entry["_first_ms"] = ts if entry["_first_ms"] is None else min(entry["_first_ms"], ts)
                entry["_last_ms"] = ts if entry["_last_ms"] is None else max(entry["_last_ms"], ts)
            entry["events"].append({
                "ts": ts,
                "time": _epoch_ms_to_ist_str(ts),
                "value": temp,
                "message": inner.get("message") or "",
            })

        result = []
        for entry in vehicles.values():
            entry["events"].sort(key=lambda e: e["ts"] if e["ts"] is not None else 0)
            val = entry["value"]
            severity = "critical" if (val is not None and val >= 40) else ("warning" if (val is not None and val >= 35) else "normal")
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

        # Highest max-temp first
        result.sort(key=lambda r: r["value"] if r["value"] is not None else -1, reverse=True)

        temps = [r["value"] for r in result if r["value"] is not None]
        return JsonResponse({
            "success": True,
            "metric": "temp",
            "vehicles": result,
            "critical_count": sum(1 for r in result if r["severity"] == "critical"),
            "fleet_value": max(temps) if temps else None,
            "total_vehicles": len(result),
            "total_events": sum(r["count"] for r in result),
        })

    except requests.exceptions.RequestException as e:
        logger.warning("vehicle_live_high_temp_api: request to livealerts API failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("vehicle_live_high_temp_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)


def _live_obd_temp_severity(val):
    if val is None:
        return "normal"
    if val >= 40:
        return "critical"
    if val >= 35:
        return "warning"
    return "normal"


@login_required
def vehicle_live_obd_high_temp_api(request):
    """
    Live high-temperature vehicles from the TWINS latest_points_obd feed.

    Separate from vehicle_live_high_temp_api (which serves the existing "Last 24
    hrs" livealerts card). Vehicles whose latest reading crosses 40 °C are kept
    for one hour (see dashboard.services.live_obd_service), so the chart shows a
    rolling last-hour view of high-temperature events rather than a single
    instant. The frontend polls this every 5 minutes.
    """
    spv = request.GET.get("spv", "").strip() or request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    try:
        payload = compute_live_alerts(
            spv, vendor,
            metric="temp",
            threshold=40,
            mode="high",
            value_fn=extract_max_temp,
            severity_fn=_live_obd_temp_severity,
        )
        return JsonResponse(payload)
    except requests.exceptions.RequestException as e:
        logger.warning("vehicle_live_obd_high_temp_api: request failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("vehicle_live_obd_high_temp_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)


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

    # Calculate date range (default last 30 days; `days` overrides for the
    # tear-sheet time filter, kept backward-compatible for existing callers).
    lookback_days = 30
    days_param = request.GET.get("days", "").strip()
    if days_param:
        try:
            lookback_days = max(1, min(int(float(days_param)), 1825))
        except (ValueError, TypeError):
            pass
    end_date = datetime.now(IST).date()
    start_date = end_date - timedelta(days=lookback_days)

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
        logger.warning("vehicle_temp_history_api: request failed: %s", e)
        return JsonResponse({"error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("vehicle_temp_history_api: unexpected error: %s", e)
        return JsonResponse({"error": "Something went wrong while loading live data."}, status=500)