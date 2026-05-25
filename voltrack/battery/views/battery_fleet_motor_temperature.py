import json
import re
from datetime import date, timedelta

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render

from battery.views.battery_temp_vs_soc import _safe_float, fetch_mcu_raw_parsed
from vehicle.vendor_spv_list import SPV_VENDOR_MAP

HIGH_TEMP_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/high-temperature"


def _default_report_date() -> str:
    return (date.today() - timedelta(days=1)).isoformat()


def _fetch_vehicle_mcu_stats(vendor, spv, registration_number, selected_date):
    cursor = None
    max_temp = None
    max_power = None
    max_torque = None

    while True:
        mcu_raw = fetch_mcu_raw_parsed(
            vendor,
            spv,
            registration_number,
            selected_date,
            columns=[
                "registration_number",
                "vendor",
                "spv",
                "motor_temperature",
                "motor_power",
                "motor_torque",
            ],
            cursor=cursor,
        )

        mcu_records = mcu_raw.get("data", [])
        for rec in mcu_records:
            temp = _safe_float(rec.get("motor_temperature"))
            power = _safe_float(rec.get("motor_power"))
            torque = _safe_float(rec.get("motor_torque"))

            if temp is not None:
                max_temp = temp if max_temp is None else max(max_temp, temp)
            if power is not None:
                max_power = power if max_power is None else max(max_power, power)
            if torque is not None:
                max_torque = torque if max_torque is None else max(max_torque, torque)

        pagination = mcu_raw.get("pagination", {})
        has_more = pagination.get("has_more", False)
        next_cursor = pagination.get("next_cursor", None)
        if not has_more or not next_cursor:
            break
        cursor = next_cursor

    return {
        "max_temp": max_temp,
        "max_power": max_power,
        "max_torque": max_torque,
    }


def _fetch_vehicle_candidates(vendor, spv, selected_date):
    params = {
        "vendor": vendor,
        "spv": spv,
        "start_date": selected_date,
        "end_date": selected_date,
    }
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}

    response = requests.get(HIGH_TEMP_API_URL, params=params, headers=headers, timeout=20)
    response.raise_for_status()
    api_data = response.json()

    all_rows = api_data.get("data", [])
    pagination = api_data.get("pagination", {})

    while pagination.get("has_next") and pagination.get("next_cursor"):
        cursor_params = {**params, "cursor": pagination["next_cursor"]}
        pg_resp = requests.get(HIGH_TEMP_API_URL, params=cursor_params, headers=headers, timeout=20)
        pg_resp.raise_for_status()
        pg_data = pg_resp.json()
        all_rows.extend(pg_data.get("data", []))
        pagination = pg_data.get("pagination", {})

    seen = set()
    candidates = []
    for row in all_rows:
        reg = (row.get("registration_number") or "").strip().upper()
        if not reg or reg in seen:
            continue
        seen.add(reg)
        row_date = row.get("date") or row.get("dt") or selected_date
        candidates.append({
            "registration_number": reg,
            "date": row_date,
        })

    return candidates


def _build_fleet_motor_temperature_data(vendor, spv, selected_date):
    candidates = _fetch_vehicle_candidates(vendor, spv, selected_date)

    rows = []
    for item in candidates:
        reg = item["registration_number"]
        stats = _fetch_vehicle_mcu_stats(vendor, spv, reg, selected_date)
        if stats["max_temp"] is None:
            continue
        rows.append({
            "registration_number": reg,
            "date": selected_date,
            "motor_temp": round(stats["max_temp"], 1),
            "motor_power": round(stats["max_power"], 1) if stats["max_power"] is not None else None,
            "motor_torque": round(stats["max_torque"], 1) if stats["max_torque"] is not None else None,
        })

    rows.sort(key=lambda r: r["motor_temp"], reverse=True)

    temps = [r["motor_temp"] for r in rows]
    critical_count = sum(1 for t in temps if t > 170)

    chart_labels = [r["registration_number"] for r in rows]
    chart_max_temps = [r["motor_temp"] for r in rows]
    chart_dates = [r["date"] for r in rows]
    chart_colors = ["rgba(220,38,38,0.8)" if temp > 170 else "rgba(59,130,246,0.8)" for temp in chart_max_temps]

    return {
        "rows": rows,
        "stats": {
            "total_vehicles": len(rows),
            "max_temp": f"{max(temps):.1f} °C" if temps else "--",
            "avg_max_temp": f"{(sum(temps) / len(temps)):.1f} °C" if temps else "--",
            "critical_count": critical_count,
        },
        "chart_labels": chart_labels,
        "chart_max_temps": chart_max_temps,
        "chart_severity_colors": chart_colors,
        "chart_dates": chart_dates,
        "has_power": any(r["motor_power"] is not None for r in rows),
        "has_torque": any(r["motor_torque"] is not None for r in rows),
    }


@login_required
def battery_fleet_motor_temperature(request):
    selected_date = request.GET.get("date", "").strip() or _default_report_date()
    spv = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    current_path = request.path
    mcu_analytics_url = re.sub(r"/battery/.*$", "/battery/mcu-analytics/", current_path)

    context = {
        "vendor": vendor,
        "date_filter": selected_date,
        "spv": spv,
        "error": None,
        "lazy_load": True,
        "mcu_analytics_url": mcu_analytics_url,
    }

    return render(request, "battery/battery_fleet_motor_temperature.html", context)


@login_required
def battery_fleet_motor_temperature_api(request):
    selected_date = request.GET.get("date", "").strip() or _default_report_date()
    spv = request.GET.get("spv", "").strip().upper() or request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")

    try:
        payload = _build_fleet_motor_temperature_data(vendor, spv, selected_date)
        return JsonResponse({
            "success": True,
            "date": selected_date,
            "spv": spv,
            "vendor": vendor,
            "stats": payload["stats"],
            "rows": payload["rows"],
            "chart_labels": payload["chart_labels"],
            "chart_max_temps": payload["chart_max_temps"],
            "chart_severity_colors": payload["chart_severity_colors"],
            "chart_dates": payload["chart_dates"],
            "has_power": payload["has_power"],
            "has_torque": payload["has_torque"],
        })
    except requests.exceptions.ConnectionError:
        return JsonResponse({"error": "Could not connect to the API backend."}, status=500)
    except requests.exceptions.Timeout:
        return JsonResponse({"error": "API request timed out. Please try again."}, status=500)
    except requests.exceptions.HTTPError as e:
        status_code = e.response.status_code if e.response else "unknown"
        return JsonResponse({"error": f"API returned HTTP {status_code}."}, status=500)
    except (ValueError, KeyError) as e:
        return JsonResponse({"error": f"Unexpected response format: {str(e)}"}, status=500)
    except Exception as e:
        return JsonResponse({"error": f"Unexpected error: {str(e)[:200]}"}, status=500)
