import csv
import json
import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render

from dashboard.export_safety import download_unavailable, safe_text
from vehicle.vendor_spv_list import SPV_VENDOR_MAP

logger = logging.getLogger(__name__)

MOTOR_TEMP_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/motor-temperature"

IST = ZoneInfo("Asia/Kolkata")

# Shown for any failure to load the data (API down, timeout, bad response). The real cause is
# always logged; the user only gets this plain message.
LOAD_ERROR_MESSAGE = "We couldn't load the motor temperature data right now. Please try again in a few minutes."

# Motor temperature severity thresholds (°C). Aligned with the per-vehicle
# Motor Temp vs Time page stat card.
CRITICAL_TEMP = 100
WARNING_TEMP = 80


def _safe_float(val):
    if val is None or val == "null" or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def motor_severity(temp):
    if temp is None:
        return "unknown"
    if temp >= CRITICAL_TEMP:
        return "critical"
    if temp >= WARNING_TEMP:
        return "warning"
    return "normal"


def _bar_color(t):
    if t is None:
        return "rgba(156,163,175,0.7)"
    if t >= CRITICAL_TEMP:
        return "rgba(220,38,38,0.8)"
    if t >= WARNING_TEMP:
        return "rgba(217,119,6,0.8)"
    return "rgba(34,197,94,0.8)"


def _safe_filename_part(value):
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", (value or "").strip()).strip("_") or "na"


def _csv_response(rows, spv, vendor, query_date):
    """The Fleet High Motor Temperature table as a CSV that opens correctly in Excel."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    filename = f"fleet_high_motor_temp_{_safe_filename_part(spv)}_{_safe_filename_part(query_date)}.csv"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\uFEFF")        # BOM: Excel reads the file as UTF-8, so "°C" in the headers is intact
    writer = csv.writer(response)
    writer.writerow([
        "Registration", "SPV", "Vendor", "Date",
        "Max Motor Temp (°C)", "Max Motor Power (kW)", "Max Motor Torque (Nm)", "Severity",
    ])
    for row in rows:
        writer.writerow([
            safe_text(row["registration_number"]),
            safe_text(row.get("spv") or ""),
            safe_text(vendor or ""),
            safe_text(str(row.get("date") or query_date)),
            row["motor_temp"],
            "" if row.get("motor_power") is None else row["motor_power"],
            "" if row.get("motor_torque") is None else row["motor_torque"],
            row["severity"].capitalize(),
        ])
    return response


@login_required
def vehicle_fleet_high_motor_temperature(request):
    date_filter = request.GET.get("date", "").strip()
    spv = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    # Default to yesterday's data when no date is chosen.
    yesterday = (datetime.now(IST) - timedelta(days=1)).date().strftime("%Y-%m-%d")
    query_date = date_filter or yesterday

    # Resolve the Motor Temp vs Time detail URL from the current path.
    # e.g. /nagpur/vehicle/fleet-high-motor-temperature/ -> /nagpur/vehicle/motor-temp-vs-time/
    current_path = request.path
    motor_detail_url = re.sub(r"/vehicle/.*$", "/vehicle/motor-temp-vs-time/", current_path)

    context = {
        "vendor": vendor,
        "date_filter": date_filter,
        "effective_date": query_date,
        "spv": spv,
        "data": [],
        "total": 0,
        "error": None,
        "motor_detail_url": motor_detail_url,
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
        params = {"vendor": vendor, "spv": spv, "start_date": query_date, "end_date": query_date}

        response = requests.get(MOTOR_TEMP_API_URL, params=params, headers=headers, timeout=(5, 20))
        response.raise_for_status()
        api_data = response.json()

        all_rows = api_data.get("data", [])

        # Cursor-based pagination (support both has_next/has_more naming).
        pagination = api_data.get("pagination", {})
        while (pagination.get("has_next") or pagination.get("has_more")) and pagination.get("next_cursor"):
            cursor_params = {**params, "cursor": pagination["next_cursor"]}
            pg_resp = requests.get(MOTOR_TEMP_API_URL, params=cursor_params, headers=headers, timeout=(5, 20))
            pg_resp.raise_for_status()
            pg_data = pg_resp.json()
            all_rows.extend(pg_data.get("data", []))
            pagination = pg_data.get("pagination", {})

        # Aggregate to one entry per vehicle holding the max motor temperature
        # (and peak power/torque) for the day.
        vehicles = {}
        for row in all_rows:
            reg = (row.get("registration_number") or "").strip().upper()
            if not reg:
                continue
            temp = _safe_float(row.get("max_motor_temperature"))
            power = _safe_float(row.get("motor_power"))
            torque = _safe_float(row.get("motor_torque"))
            row_date = row.get("dt") or row.get("date") or query_date

            entry = vehicles.setdefault(reg, {
                "registration_number": reg,
                "spv": row.get("spv") or spv,
                "date": row_date,
                "motor_temp": None,
                "motor_power": None,
                "motor_torque": None,
            })
            if temp is not None:
                entry["motor_temp"] = temp if entry["motor_temp"] is None else max(entry["motor_temp"], temp)
            if power is not None:
                entry["motor_power"] = power if entry["motor_power"] is None else max(entry["motor_power"], power)
            if torque is not None:
                entry["motor_torque"] = torque if entry["motor_torque"] is None else max(entry["motor_torque"], torque)

        rows = []
        for entry in vehicles.values():
            if entry["motor_temp"] is None:
                continue
            entry["motor_temp"] = round(entry["motor_temp"], 1)
            entry["motor_power"] = round(entry["motor_power"], 1) if entry["motor_power"] is not None else None
            entry["motor_torque"] = round(entry["motor_torque"], 1) if entry["motor_torque"] is not None else None
            entry["severity"] = motor_severity(entry["motor_temp"])
            rows.append(entry)

        rows.sort(key=lambda r: r["motor_temp"], reverse=True)

        # Download: the vehicles in the table, for the date the page is showing.
        if request.GET.get("export_csv") and rows:
            return _csv_response(rows, spv, vendor, query_date)

        temps = [r["motor_temp"] for r in rows]
        overall_max = max(temps) if temps else None
        avg_max = round(sum(temps) / len(temps), 1) if temps else None
        critical_count = sum(1 for r in rows if r["severity"] == "critical")

        chart_labels = [r["registration_number"] for r in rows]
        chart_max_temps = [r["motor_temp"] for r in rows]
        chart_dates = [r["date"] for r in rows]
        chart_colors = [_bar_color(t) for t in chart_max_temps]

        context.update({
            "data": rows,
            "total": len(rows),
            "effective_date": query_date,
            "stats": {
                "total_vehicles": len(rows),
                "max_temp": f"{overall_max} °C" if overall_max is not None else "--",
                "avg_max_temp": f"{avg_max} °C" if avg_max is not None else "--",
                "critical_count": critical_count,
            },
            "chart_labels": json.dumps(chart_labels),
            "chart_max_temps": json.dumps(chart_max_temps),
            "chart_severity_colors": json.dumps(chart_colors),
            "chart_dates": json.dumps(chart_dates),
        })

    except requests.exceptions.ConnectionError:
        logger.warning("vehicle_fleet_high_motor_temperature: connection error", exc_info=True)
        context["error"] = LOAD_ERROR_MESSAGE
    except requests.exceptions.Timeout:
        logger.warning("vehicle_fleet_high_motor_temperature: timeout", exc_info=True)
        context["error"] = LOAD_ERROR_MESSAGE
    except requests.exceptions.HTTPError as e:
        # A Response is falsy for 4xx/5xx, so test `is not None`, not truthiness.
        status_code = e.response.status_code if e.response is not None else None
        logger.warning("vehicle_fleet_high_motor_temperature: upstream HTTP %s", status_code, exc_info=True)
        if status_code == 404:
            # Could be "no data for that date" or a wrong endpoint after a deploy; log loudly.
            logger.error("vehicle_fleet_high_motor_temperature: upstream 404 for %s", MOTOR_TEMP_API_URL)
            context["error"] = "No data found for the selected filters. Try a different date."
        else:
            context["error"] = LOAD_ERROR_MESSAGE
    except (ValueError, KeyError):
        logger.error("vehicle_fleet_high_motor_temperature: unexpected response format", exc_info=True)
        context["error"] = LOAD_ERROR_MESSAGE
    except Exception:
        logger.exception("vehicle_fleet_high_motor_temperature: unexpected error")
        context["error"] = LOAD_ERROR_MESSAGE

    if request.GET.get("export_csv"):
        return download_unavailable(context.get("error"))       # not a silent page reload
    return render(request, "vehicle/vehicle_fleet_high_motor_temperature.html", context)
