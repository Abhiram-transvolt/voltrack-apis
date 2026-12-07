# Modal view: voltage vs time (single day) for a vehicle.
#
# Powers the click-through modal on the Voltage Range report and the
# Vehicle Tear Sheet voltage chart. Fetches one day of BMS data from the
# /bms/updated  or  /raw-parsed/bms-raw-parsed  endpoint (chosen by SPV),
# requesting only the voltage-related columns via the `columns` filter, and
# returns a time-ordered series of overall voltage + per-pack voltages.
from datetime import datetime

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse

from dashboard.vendor_spv_list import VENDOR_SPV_LIST

# Reuse the proven API-routing, fetching and series helpers from the
# Temperature-vs-SOC view so routing/auth/parsing stay in one place.
from dashboard.spv_registry import bms_api_for
from battery.views.battery_temp_vs_soc import (
    _ACCESS_DENIED,
    _requested_project,
    IST,
    _records_to_chart_series,
    fetch_bms,
    fetch_bms_raw_parsed,
    get_ist_dt,
)

# Compulsory columns the API always returns + the voltage columns we need.
_COMMON_COLS = ["registration_number", "vendor", "spv", "gps_time", "event_datetime"]

# Voltages at or below this are treated as sensor dropouts, not real readings.
_MIN_VALID_VOLTAGE = 0.0


def _drop_sensor_glitches(values):
    """Replace non-positive (sensor-dropout) voltage readings with None."""
    return [v if (v is not None and v > _MIN_VALID_VOLTAGE) else None for v in values]


def _volt_columns(api_key: str, vendor: str) -> list[str]:
    """Minimal column set so the API only returns voltage data we plot."""
    if vendor == "eka":
        # NAGPUR (raw-parsed/eka): only per-pack voltages exist.
        return _COMMON_COLS + [
            "a_battery_pack_voltage", "b_battery_pack_voltage", "c_battery_pack_voltage",
        ]
    if api_key == "bms_raw_parsed":
        # ULTRATECH (raw-parsed/intangles): single overall voltage column.
        return _COMMON_COLS + ["voltage"]
    # MBMT / UMT / VECV (bms/intangles): overall + per-pack voltages.
    return _COMMON_COLS + [
        "voltage", "hves1_voltage_level",
        "a_battery_pack_voltage", "b_battery_pack_voltage",
    ]


def _fetch_all_pages(api_key, vendor, spv, reg, date, cols):
    """Walk cursor pagination and collect every record for the day."""
    records = []
    cursor = None
    for _ in range(50):  # safety cap against runaway pagination
        if api_key == "bms_raw_parsed":
            raw = fetch_bms_raw_parsed(vendor, spv, reg, date, columns=cols, cursor=cursor)
        else:
            raw = fetch_bms(vendor, spv, reg, date, columns=cols, cursor=cursor)
        records.extend(raw.get("data", []))
        pagination = raw.get("pagination", {})
        if not pagination.get("has_more"):
            break
        cursor = pagination.get("next_cursor")
        if not cursor:
            break
    return records


@login_required
def vehicle_voltage_timeseries_api(request):
    """Return one day of voltage vs time for a single vehicle."""
    # The session project, or an explicit ?spv= the user is allowed to use.
    selected_project = _requested_project(request)
    if selected_project is _ACCESS_DENIED:
        return JsonResponse({"error": "You don't have access to this project."}, status=403)

    spv = selected_project
    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg = request.GET.get("registration_number", "").strip().upper()
    date = request.GET.get("date", "").strip()

    if not reg:
        return JsonResponse({"error": "registration_number is required"}, status=400)
    if not date:
        return JsonResponse({"error": "date is required"}, status=400)
    if not vendor:
        return JsonResponse({"error": "No vendor configured for this project"}, status=400)

    api_key = bms_api_for(spv)
    cols = _volt_columns(api_key, vendor)

    try:
        records = _fetch_all_pages(api_key, vendor, spv, reg, date, cols)
    except requests.exceptions.ConnectionError:
        return JsonResponse({"error": "Could not connect to the API."}, status=502)
    except requests.exceptions.Timeout:
        return JsonResponse({"error": "API request timed out."}, status=504)
    except requests.exceptions.HTTPError as e:
        code = e.response.status_code if e.response else "unknown"
        return JsonResponse({"error": f"API returned HTTP {code}."}, status=502)
    except Exception as e:
        return JsonResponse({"error": str(e)[:200]}, status=500)

    # Keep only points that fall on the requested IST day (the /bms endpoint
    # fetches an extra prior day to catch the midnight boundary).
    def _on_selected_day(rec):
        dt = get_ist_dt(rec)
        return dt is not None and dt.strftime("%Y-%m-%d") == date

    records = [r for r in records if _on_selected_day(r)]

    # Sort ascending by IST timestamp so the line reads left-to-right.
    records = sorted(records, key=lambda r: get_ist_dt(r) or datetime.min.replace(tzinfo=IST))

    series = _records_to_chart_series(records, vendor)

    # Filter out sensor glitches: a battery voltage is always a positive number
    # well above zero, so non-positive readings are sensor dropouts. Null them
    # out (the chart bridges the gaps) so they don't drag the line to zero.
    voltage = _drop_sensor_glitches(series["chart_voltage"])
    pack_a = _drop_sensor_glitches(series["pack_volt_a"])
    pack_b = _drop_sensor_glitches(series["pack_volt_b"])
    pack_c = _drop_sensor_glitches(series["pack_volt_c"])
    has_pack_data = any(v is not None for v in pack_a + pack_b + pack_c)

    return JsonResponse({
        "success":              True,
        "registration_number":  reg,
        "date":                 date,
        "timestamps":           series["chart_timestamps"],
        "voltage":              voltage,
        "pack_volt_a":          pack_a,
        "pack_volt_b":          pack_b,
        "pack_volt_c":          pack_c,
        "has_pack_data":        has_pack_data,
    })
