import logging
from datetime import datetime, timedelta

import requests

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render

from dashboard import spv_registry
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from battery.views.battery_temp_vs_soc import (
    _ACCESS_DENIED,
    _requested_project,
    IST,
    _empty_ctx,
    _safe_float,
    fetch_mcu_raw_parsed,
    get_ist_dt,
    ist_chart_label,
)

logger = logging.getLogger(__name__)

DAILY_WINDOW_DAYS = 14      # projects without raw readings: one point per day, this many days up to the date


def fetch_daily_motor_temperature(vendor, spv, reg, date):
    """Daily maximum motor temperature (analytics service), shaped like the raw readings the page expects."""
    end = datetime.strptime(date, "%Y-%m-%d")
    params = {"vendor": vendor, "spv": spv, "registration_number": reg,
              "start_date": (end - timedelta(days=DAILY_WINDOW_DAYS - 1)).strftime("%Y-%m-%d"), "end_date": date}
    base = settings.VOLTRACK_API_BASE_URL.rstrip("/")
    response = requests.get(f"{base}/analytics/motor-temperature", params=params,
                            headers={"x-api-key": settings.PROCESSED_API_TOKEN}, timeout=30)
    response.raise_for_status()
    records = []
    for row in response.json().get("data", []):
        if (row.get("registration_number") or "").strip().upper() != reg:
            continue
        stamp = str(row.get("timestamp") or row.get("dt") or "")[:19].replace(" ", "T")
        if len(stamp) == 10:
            stamp += "T00:00:00"
        records.append({"event_datetime": stamp.replace("T", " "), "motor_temperature": row.get("max_motor_temperature"),
                        "motor_power": row.get("motor_power"), "motor_torque": row.get("motor_torque")})
    return {"data": records, "pagination": {}}


LOAD_ERROR = "We couldn't load the motor temperature data right now. Please try again in a few minutes."


@login_required
def vehicle_motor_temp_vs_time(request):
    # The session project, or an explicit ?spv= the user is allowed to use.
    selected_project = _requested_project(request)
    if selected_project is _ACCESS_DENIED:
        return HttpResponseForbidden("You don't have access to this project.")

    is_embed = request.GET.get("embed", "").lower() in ("1", "true", "yes")

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg = request.GET.get("registration_number", "").strip().upper()
    spv = selected_project
    date = request.GET.get("date", "").strip()

    # Default to today's date (IST) if not provided — mirrors battery_temp_vs_soc
    if not date:
        date = datetime.now(IST).strftime("%Y-%m-%d")

    ctx = _empty_ctx(vendor, reg, spv, date)
    ctx["is_embed"] = is_embed

    if not reg or not date:
        return render(request, "vehicle/vehicle_motor_temp_vs_time.html", ctx)

    if not vendor:
        ctx["error"] = "No vendor configured for the current project. Please switch projects."
        return render(request, "vehicle/vehicle_motor_temp_vs_time.html", ctx)

    # The page loads charts lazily through its API endpoint.
    ctx["lazy_load"] = True
    return render(request, "vehicle/vehicle_motor_temp_vs_time.html", ctx)


@login_required
def vehicle_motor_temp_vs_time_api(request):
    # The session project, or an explicit ?spv= the user is allowed to use.
    selected_project = _requested_project(request)
    if selected_project is _ACCESS_DENIED:
        return JsonResponse({"error": "You don't have access to this project."}, status=403)

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg = request.GET.get("registration_number", "").strip().upper()
    spv = selected_project
    date = request.GET.get("date", "").strip()
    cursor = request.GET.get("cursor", "").strip() or None

    if not reg or not date:
        return JsonResponse({"error": "Missing registration_number or date"}, status=400)

    if not vendor:
        return JsonResponse({"error": "No vendor configured for this project"}, status=400)

    try:
        config = spv_registry.config_for(spv)
        if config and config.motor_temp_daily:
            mcu_raw = fetch_daily_motor_temperature(vendor, spv, reg, date)
        else:
            mcu_raw = fetch_mcu_raw_parsed(
                vendor,
                spv,
                reg,
                date,
                columns=[
                    "registration_number",
                    "gps_time",
                    "event_datetime",
                    "vendor",
                    "spv",
                    "motor_temperature",
                    "motor_power",
                    "motor_torque",
                ],
                cursor=cursor,
            )

        mcu_records = mcu_raw.get("data", [])
        mcu_records = sorted(
            mcu_records,
            key=lambda r: get_ist_dt(r) or datetime.min.replace(tzinfo=IST),
        )

        chart_timestamps = []
        chart_motor_temperature = []
        chart_motor_power = []
        chart_motor_torque = []

        for rec in mcu_records:
            label = ist_chart_label(rec)
            if label is None:
                continue
            chart_timestamps.append(label)
            chart_motor_temperature.append(_safe_float(rec.get("motor_temperature")))
            chart_motor_power.append(_safe_float(rec.get("motor_power")))
            chart_motor_torque.append(_safe_float(rec.get("motor_torque")))

        valid_temp = [v for v in chart_motor_temperature if v is not None]
        valid_power = [v for v in chart_motor_power if v is not None]
        valid_torque = [v for v in chart_motor_torque if v is not None]

        pagination = mcu_raw.get("pagination", {})
        has_more = pagination.get("has_more", False)
        next_cursor = pagination.get("next_cursor", None)

        stats = {
            "registration_number": reg,
            "date": date,
            "spv": spv,
            "vendor": vendor,
            "total_points": len(chart_timestamps),
            "max_temp": max(valid_temp) if valid_temp else None,
            "max_power": max(valid_power) if valid_power else None,
            "max_torque": max(valid_torque) if valid_torque else None,
        }

        return JsonResponse(
            {
                "success": True,
                "stats": stats,
                "has_more": has_more,
                "next_cursor": next_cursor,
                "chart_timestamps": chart_timestamps,
                "chart_motor_temperature": chart_motor_temperature,
                "chart_motor_power": chart_motor_power,
                "chart_motor_torque": chart_motor_torque,
            }
        )

    except requests.exceptions.RequestException:
        # Upstream data service failed (down, timeout, bad status): the real cause goes to the log and
        # the user gets a plain message.
        logger.exception("vehicle_motor_temp_vs_time_api: data service error for %s on %s (%s)", reg, date, spv)
        return JsonResponse({"error": LOAD_ERROR}, status=502)
    except Exception:
        # A bug on our side, not the data service: still a plain message, but a 500 so it is not mistaken
        # for an upstream outage in monitoring.
        logger.exception("vehicle_motor_temp_vs_time_api: unexpected error for %s on %s (%s)", reg, date, spv)
        return JsonResponse({"error": LOAD_ERROR}, status=500)
