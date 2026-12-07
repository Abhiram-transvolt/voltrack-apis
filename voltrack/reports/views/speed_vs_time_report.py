import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.http import HttpResponseForbidden, JsonResponse

from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from battery.views.battery_temp_vs_soc import _ACCESS_DENIED, _requested_project

import os
from dotenv import load_dotenv

load_dotenv()


logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
SPEED_LOCATION_API_URL = os.getenv('VOLTRACK_API_BASE_URL') + "/location"


def _safe_filename_part(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return "unknown"
    return "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in value)


def _headers():
    return {"X-API-KEY": settings.VOLTRACK_API_TOKEN}


def _parse_dt(record):
    gps_time = record.get("gps_time")
    if gps_time:
        try:
            ts = int(str(gps_time).strip())
            if ts > 1e12:
                ts //= 1000
            return datetime.fromtimestamp(ts, tz=IST)
        except (ValueError, TypeError, OSError):
            pass

    event_date = record.get("event_datetime")
    if event_date:
        try:
            return datetime.strptime(str(event_date).strip(), "%Y-%m-%d").replace(tzinfo=IST)
        except ValueError:
            try:
                return datetime.fromisoformat(str(event_date)).replace(tzinfo=IST)
            except ValueError:
                return None
    return None


def _format_ist(dt):
    if not dt:
        return "-"
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p")


def _fetch_location_page(params, timeout=30):
    response = requests.get(
        SPEED_LOCATION_API_URL,
        params=params,
        headers=_headers(),
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def _fetch_location_rows(base_params):
    rows = []
    next_cursor = None

    for _ in range(20):
        params = dict(base_params)
        if next_cursor:
            params["cursor"] = next_cursor

        payload = _fetch_location_page(params)
        page_rows = payload.get("data", []) if isinstance(payload, dict) else []
        rows.extend(page_rows)

        pagination = payload.get("pagination", {}) if isinstance(payload, dict) else {}
        if not pagination.get("has_more"):
            break

        next_cursor = pagination.get("next_cursor")
        if not next_cursor:
            break

    return rows


def _build_series(rows):
    parsed_rows = []
    for row in rows:
        dt = _parse_dt(row)
        if not dt:
            continue
        try:
            speed = float(row.get("speed")) if row.get("speed") is not None else None
        except (TypeError, ValueError):
            speed = None
        if speed is None:
            continue
        try:
            altitude = float(row.get("altitude")) if row.get("altitude") is not None else None
        except (TypeError, ValueError):
            altitude = None
        parsed_rows.append((dt, speed, altitude, row))

    parsed_rows.sort(key=lambda item: item[0])

    chart_timestamps = [dt.strftime("%Y-%m-%dT%H:%M:%S") for dt, _, _, _ in parsed_rows]
    chart_speed = [round(speed, 1) for _, speed, _, _ in parsed_rows]
    chart_altitude = [round(alt, 1) if alt is not None else None for _, _, alt, _ in parsed_rows]

    if not parsed_rows:
        return {
            "chart_timestamps": chart_timestamps,
            "chart_speed": chart_speed,
            "chart_altitude": chart_altitude,
            "first_time": None,
            "last_time": None,
            "peak_speed_time": None,
            "peak_speed": None,
            "avg_speed": None,
            "peak_altitude": None,
            "total_points": 0,
        }

    peak_dt, peak_speed, _, _ = max(parsed_rows, key=lambda item: item[1])
    speed_values = [speed for _, speed, _, _ in parsed_rows]
    altitude_values = [alt for _, _, alt, _ in parsed_rows if alt is not None]
    
    peak_alt = max(altitude_values) if altitude_values else None
    avg_alt = sum(altitude_values) / len(altitude_values) if altitude_values else None
    
    return {
        "chart_timestamps": chart_timestamps,
        "chart_speed": chart_speed,
        "chart_altitude": chart_altitude,
        "first_time": _format_ist(parsed_rows[0][0]),
        "last_time": _format_ist(parsed_rows[-1][0]),
        "peak_speed_time": _format_ist(peak_dt),
        "peak_speed": round(peak_speed, 1),
        "avg_speed": round(sum(speed_values) / len(speed_values), 1),
        "peak_altitude": round(peak_alt, 1) if peak_alt is not None else None,
        "total_points": len(parsed_rows),
    }


def _empty_ctx(vendor, reg, spv, start_date, end_date):
    return {
        "vendor": vendor,
        "registration_number": reg,
        "spv": spv,
        "start_date": start_date,
        "end_date": end_date,
        "error": None,
        "chart_timestamps": json.dumps([]),
        "chart_speed": json.dumps([]),
        "chart_altitude": json.dumps([]),
        "stats": {
            "total_points": "--",
            "avg_speed": "--",
            "peak_speed": "--",
            "peak_speed_time": "--",
            "first_time": "--",
            "last_time": "--",
            "peak_altitude": "--",
        },
    }


@login_required
def speed_vs_time_report(request):
    """Lazy-loading view — returns page shell immediately without fetching data."""
    # The session project, or an explicit ?spv= the user is allowed to use.
    selected_project = _requested_project(request)
    if selected_project is _ACCESS_DENIED:
        return HttpResponseForbidden("You don't have access to this project.")

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg = request.GET.get("registration_number", "").strip().upper()

    # Use a single date picker defaulting to yesterday
    today = datetime.now().date()
    default_date = today - timedelta(days=1)
    date = request.GET.get("date", "").strip() or default_date.strftime("%Y-%m-%d")
    start_date = date
    end_date = date

    ctx = _empty_ctx(vendor, reg, selected_project, start_date, end_date)
    ctx["date"] = date
    ctx["lazy_load"] = True  # Enable lazy loading

    return render(request, "reports/speed_vs_time_report.html", ctx)


@login_required
def speed_vs_time_report_api(request):
    """JSON API endpoint for speed data fetched via AJAX."""
    # The session project, or an explicit ?spv= the user is allowed to use.
    selected_project = _requested_project(request)
    if selected_project is _ACCESS_DENIED:
        return JsonResponse({"error": "You don't have access to this project."}, status=403)

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg = request.GET.get("registration_number", "").strip().upper()
    date = request.GET.get("date", "").strip()

    if not reg or not date:
        return JsonResponse({"error": "Missing registration_number or date"}, status=400)

    if not vendor:
        return JsonResponse({"error": "No vendor configured for this project"}, status=400)

    try:
        start_dt = datetime.strptime(date, "%Y-%m-%d").date()
        end_dt = datetime.strptime(date, "%Y-%m-%d").date()

        base_params = {
            "registration_number": reg,
            "start_date": date,
            "end_date": date,
            "spv": selected_project,
            "vendor": vendor,
        }

        rows = _fetch_location_rows(base_params)
        series = _build_series(rows)

        if series["total_points"] == 0:
            return JsonResponse({"error": "No speed data found for the selected filters"}, status=404)

        return JsonResponse({
            "success": True,
            "chart_timestamps": series["chart_timestamps"],
            "chart_speed": series["chart_speed"],
            "chart_altitude": series["chart_altitude"],
            "stats": {
                "total_points": series["total_points"],
                "avg_speed": f'{series["avg_speed"]:.1f}' if series["avg_speed"] is not None else "--",
                "peak_speed": f'{series["peak_speed"]:.1f}' if series["peak_speed"] is not None else "--",
                "peak_speed_time": series["peak_speed_time"],
                "first_time": series["first_time"],
                "last_time": series["last_time"],
                "peak_altitude": f'{series["peak_altitude"]:.1f}' if series["peak_altitude"] is not None else "--",
            },
        })

    except requests.exceptions.ConnectionError:
        return JsonResponse({"error": "Could not connect to the API. Please check the service endpoint."}, status=500)
    except requests.exceptions.Timeout:
        return JsonResponse({"error": "API request timed out after 30 seconds. Please try again."}, status=500)
    except requests.exceptions.HTTPError as exc:
        status_code = exc.response.status_code if exc.response else "unknown"
        return JsonResponse({"error": f"API returned HTTP {status_code}. Please check your filters."}, status=500)
    except ValueError:
        return JsonResponse({"error": "Invalid date format. Use YYYY-MM-DD."}, status=400)
    except Exception as exc:
        logger.exception("Unexpected error in speed_vs_time_report_api")
        return JsonResponse({"error": f"An unexpected error occurred: {str(exc)[:200]}"}, status=500)