from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from dashboard.models.vehicleTypeMaster.vehicleMaster import Vehicle
import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from dashboard.services.project_access import spv_override_allowed

from battery.services.twins_api_service import TwinsAPIService
from battery.views.battery_energy_consumption import _fetch_energy_efficiency_data
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from vehicle.vendor_spv_list import SPV_VENDOR_MAP
from ..project_routing import (
    build_project_prefixed_path,
    get_default_project_code,
    normalize_project_code,
)

__all__ = [
    "vehicle_dashboard",
    "vehicle_dashboard_live_api",
    "vehicle_dashboard_extras_api",
    "vehicle_dashboard_cell_imbal_api",
    "vehicle_dashboard_search_api",
    "vehicle_dashboard_global_search_api",
    "vehicle_dashboard_alerts_summary_api",
    "vehicle_dashboard_dtc_summary_api",
]

HISTORY_DAYS = 15

# Safety cap on the tear sheet's intervention log dump — full history is wanted,
# not a recent window, but an unbounded query would serialize a vehicle's
# entire lifetime of logs into one JSON response.
INTERVENTION_LOGS_MAX = 500

IST = ZoneInfo("Asia/Kolkata")

# Per-project SPV value expected by the TWINS API (defaults to the project code).
TWINS_SPV_OVERRIDES = {
    "NAGPUR": getattr(settings, "TWINS_NAGPUR_SPV", "nagpur"),
}

_PACKS = ["A", "B", "C"]


def _twins_params(selected_project):
    """Return (vendor, spv) to send to the TWINS API for a project."""
    vendor = SPV_VENDOR_MAP.get(selected_project, "intangles")
    spv = TWINS_SPV_OVERRIDES.get(selected_project, selected_project)
    return vendor, spv


def _f(val):
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _avg(values):
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def _charging_label(point):
    """Derive a human-readable activity label from the live point."""
    charging = _f(point.get("charging_status"))
    speed = _f(point.get("speed")) or 0
    if charging == 1:
        return "Charging", "charging"
    if speed > 0:
        return "Running", "running"
    return "Idle", "idle"


def _data_age_minutes(point):
    raw = point.get("event_datetime")
    if not raw:
        return None
    try:
        dt = datetime.strptime(str(raw).strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
    except ValueError:
        return None
    delta = datetime.now(IST) - dt
    return max(0, int(delta.total_seconds() // 60))


def _parse_live_point(point):
    """Turn a raw TWINS point into the clean payload the template renders."""
    packs = []
    for p in _PACKS:
        pk = p.lower()
        temp_high = _f(point.get(f"{pk}_cell_temperature_highest"))
        temp_low = _f(point.get(f"{pk}_cell_temperature_lowest"))
        soc = _f(point.get(f"{pk}_battery_pack_soc"))
        voltage = _f(point.get(f"{pk}_battery_pack_voltage"))
        current = _f(point.get(f"{pk}_battery_pack_current"))
        cell_min = _f(point.get(f"{pk}_min_cell_volt"))
        cell_max = _f(point.get(f"{pk}_max_cell_volt"))

        if any(v is not None for v in (temp_high, temp_low, soc, voltage, current)):
            packs.append({
                "name": p,
                "temp_high": temp_high,
                "temp_low": temp_low,
                "soc": soc,
                "voltage": voltage,
                "current": current,
                "cell_volt_min": cell_min,
                "cell_volt_max": cell_max,
            })

    temp_highs = [p["temp_high"] for p in packs if p["temp_high"] is not None]
    temp_lows = [p["temp_low"] for p in packs if p["temp_low"] is not None]
    # gti / jm_baxi / eim report a single vehicle-level cell temperature, not per-pack.
    if not temp_highs:
        temp_highs = [t for t in (_f(point.get("cell_temperature_highest")),) if t is not None]
    if not temp_lows:
        temp_lows = [t for t in (_f(point.get("cell_temperature_lowest")),) if t is not None]
    pack_socs = [p["soc"] for p in packs if p["soc"] is not None]
    cell_mins = [p["cell_volt_min"] for p in packs if p["cell_volt_min"] is not None]
    cell_maxes = [p["cell_volt_max"] for p in packs if p["cell_volt_max"] is not None]

    soc = _f(point.get("soc"))
    if soc is None:
        soc = _avg(pack_socs)

    # Pack-level cell voltage extremes + spread (criteria: total/min/max cell
    # voltage and cell voltage difference).
    cell_volt_min = min(cell_mins) if cell_mins else None
    cell_volt_max = max(cell_maxes) if cell_maxes else None
    cell_volt_delta = (
        round(cell_volt_max - cell_volt_min, 3)
        if (cell_volt_min is not None and cell_volt_max is not None)
        else None
    )
    pack_voltage = _avg([p["voltage"] for p in packs])

    activity_label, activity_key = _charging_label(point)

    return {
        "registration_number": point.get("registration_number"),
        "vendor": point.get("vendor"),
        "spv": point.get("spv"),
        "last_updated": point.get("event_datetime"),
        "data_age_minutes": _data_age_minutes(point),
        "soc": round(soc, 1) if soc is not None else None,
        "temp_high": max(temp_highs) if temp_highs else None,
        "temp_low": min(temp_lows) if temp_lows else None,
        "voltage": pack_voltage,
        "current": _avg([p["current"] for p in packs]),
        "cell_volt_min": cell_volt_min,
        "cell_volt_max": cell_volt_max,
        "cell_volt_delta": cell_volt_delta,
        "speed": _f(point.get("speed")),
        "odometer": _f(point.get("vcu_odometer") or point.get("odometer")),
        "latitude": _f(point.get("latitude")),
        "longitude": _f(point.get("longitude")),
        "activity_label": activity_label,
        "activity_key": activity_key,
        "packs": packs,
    }


@login_required
def vehicle_dashboard(request):
    """
    Per-vehicle analytics hub: live telemetry (TWINS) plus 15-day history
    charts that deep-link into the existing detail pages.
    """
    selected_project = request.session.get("selected_project", "ULTRATECH")
    vendor, _spv = _twins_params(selected_project)

    # Optional vehicle to auto-load (used by the sidebar global tear-sheet search).
    initial_reg = request.GET.get("registration_number", "").strip().upper()

    def prefixed(name):
        return build_project_prefixed_path(reverse(name), selected_project)

    context = {
        "selected_project": selected_project,
        "initial_reg": initial_reg,
        "vendor": vendor,
        "dark_theme": request.session.get("theme") == "dark",
        # API endpoints (project-prefixed so no redirect hop on fetch)
        "live_api_url": prefixed("dashboard:vehicle_dashboard_live_api"),
        "suggest_url": prefixed("dashboard:api_vehicle_suggestions"),
        "search_api_url": prefixed("dashboard:vehicle_dashboard_search_api"),
        "alerts_summary_url": prefixed("dashboard:vehicle_dashboard_alerts_summary_api"),
        "dtc_summary_url": prefixed("dashboard:vehicle_dashboard_dtc_summary_api"),
        "low_soc_report_url": prefixed("reports:low_soc_report"),
        "fleet_mileage_url": prefixed("battery:fleet_mileage"),
        "soh_history_url": prefixed("battery:vehicle_soh_history_api"),
        "temp_history_url": prefixed("vehicle:vehicle_temp_history_api"),
        # Deep links to existing detail pages
        "tear_sheet_url": prefixed("vehicle:vehicle_tear_sheet"),
        "vehicle_detail_base_url": build_project_prefixed_path("/vehicles/", selected_project),
        "vehicle_detail_api_base_url": build_project_prefixed_path("/api/vehicle-detail/", selected_project),
        "temp_vs_soc_url": prefixed("battery:temp_vs_soc"),
        "health_overview_url": prefixed("battery:health_overview"),
        "extras_url": prefixed("dashboard:vehicle_dashboard_extras_api"),
        "cell_imbal_url": prefixed("dashboard:vehicle_dashboard_cell_imbal_api"),
        "energy_consumption_url": prefixed("battery:energy_consumption"),
        "voltage_range_url": prefixed("vehicle:vehicle_min_max_voltage"),
        "voltage_differential_url": prefixed("reports:voltage_differential_report"),
        "intervention_logs_url": prefixed("vehicle:battery_intervention_logs"),
        "mcu_analytics_url": prefixed("vehicle:motor_temp_vs_time"),
        "speed_violation_url": prefixed("reports:speed_violation_report"),
        "alerts_url": prefixed("vehicle:vehicle_alerts"),
        "fleet_high_temp_url": prefixed("vehicle:vehicle_fleet_high_temperature"),
        "soc_jumps_drops_url": prefixed("vehicle:vehicle_soc_jumps_and_drops"),
        "validate_api_url": prefixed("dashboard:api_validate_vehicle_number"),
    }
    return render(request, "dashboard/vehicle_dashboard.html", context)


@login_required
@spv_override_allowed
def vehicle_dashboard_live_api(request):
    """JSON: latest live telemetry for one vehicle from the TWINS API."""
    reg = request.GET.get("registration_number", "").strip().upper()
    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    selected_project = (
        normalize_project_code(request.GET.get("spv"))
        or normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )
    vendor, spv = _twins_params(selected_project)

    try:
        point = TwinsAPIService().get_latest_points_combined(vendor, spv, reg)
        # print("fetching live data",point)
    except Exception as e:
        return JsonResponse({"error": f"Live data error: {str(e)[:200]}"}, status=500)

    if not point:
        return JsonResponse({
            "success": True,
            "found": False,
            "registration_number": reg,
        })

    return JsonResponse({
        "success": True,
        "found": True,
        "data": _parse_live_point(point),
    })


# ─────────────────────────── Extras: history + meta + logs ──────────────────────

def _fetch_efficiency_history(selected_project, reg, start_date, end_date):
    """Per-day energy efficiency for one vehicle in the date range."""
    raw = _fetch_energy_efficiency_data(selected_project, start_date, end_date) or {}
    rows = raw.get("data", []) or []
    out = []
    for r in rows:
        if (r.get("registration_number") or "").upper() != reg:
            continue
        km = _f(r.get("distance_km"))
        dis = _f(r.get("total_discharge_pct"))
        if (km is None or km < 1) or (dis is None):
            # Only ignore if missing km/dis or km < 1km.
            continue
        out.append({
            "date": r.get("dt", ""),
            "kwh_per_km": round(_f(r.get("efficiency_kwh_per_km")) or 0.0, 2),
            "kwh": round(_f(r.get("energy_consumed_kwh")) or 0.0, 2),
            "km": round(km, 2),
        })
    out.sort(key=lambda x: x["date"])
    return out


def _fetch_voltage_history(spv, reg, start_date, end_date):
    """Per-day voltage min/max/delta for one vehicle via /analytics/battery-voltage."""
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")
    url = f"{settings.VOLTRACK_API_BASE_URL.rstrip('/')}/analytics/battery-voltage"
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}
    params = {
        "vendor": vendor,
        "spv": spv,
        "start_date": start_date.strftime("%Y-%m-%d"),
        "end_date": end_date.strftime("%Y-%m-%d"),
        "limit":1500
    }

    rows, cursor = [], None
    try:
        while True:
            p = dict(params)
            if cursor:
                p["cursor"] = cursor
            resp = requests.get(url, params=p, headers=headers, timeout=20)
            resp.raise_for_status()
            data = resp.json() or {}
            rows.extend(data.get("data", []) or [])
            pg = data.get("pagination", {}) or {}
            if not pg.get("has_next"):
                break
            cursor = pg.get("next_cursor")
            if not cursor:
                break
    except requests.exceptions.RequestException:
        return []

    out = []
    for r in rows:
        if (r.get("registration_number") or "").upper() != reg:
            continue
        per_pack_mins, per_pack_maxes = [], []
        for pk in ("a", "b", "c"):
            v_min = _f(r.get(f"{pk}_voltage_min"))
            v_max = _f(r.get(f"{pk}_voltage_max"))
            if v_min is not None: per_pack_mins.append(v_min)
            if v_max is not None: per_pack_maxes.append(v_max)
        v_min = min(per_pack_mins) if per_pack_mins else _f(r.get("voltage_min"))
        v_max = max(per_pack_maxes) if per_pack_maxes else _f(r.get("voltage_max"))
        if v_min is None and v_max is None:
            continue
        delta = round((v_max or 0) - (v_min or 0), 2) if (v_min is not None and v_max is not None) else None
        out.append({
            "date": r.get("dt") or r.get("date", ""),
            "v_min": round(v_min, 2) if v_min is not None else None,
            "v_max": round(v_max, 2) if v_max is not None else None,
            "delta": delta,
        })
    out.sort(key=lambda x: x["date"])
    return out


def _fetch_cell_imbalance_history(spv, reg, start_date, end_date):
    """Per-day per-pack cell voltage differential for one vehicle.

    Uses the same /analytics/voltage-differential source as the Cell Voltage
    Imbalance report (reports:voltage_differential_report), so the numbers stay
    consistent.  Returns [{date, a_diff, b_diff, c_diff}] sorted by date.
    Only days with at least one non-zero pack diff are included.
    """
    from reports.services.voltage_differential_service import fetch_voltage_differentials

    rows, cursor = [], None
    try:
        while True:
            params = {
                "spv": spv,
                "registration_number": reg,
                "start_date": start_date.strftime("%Y-%m-%d"),
                "end_date": end_date.strftime("%Y-%m-%d"),
                "limit": 500,
            }
            if cursor:
                params["cursor"] = cursor
            resp = fetch_voltage_differentials(**params)
            if not resp:
                break
            if isinstance(resp, dict):
                rows.extend(resp.get("data", []) or [])
                pg = resp.get("pagination", {}) or {}
                if not pg.get("has_next"):
                    break
                cursor = pg.get("next_cursor")
                if not cursor:
                    break
            elif isinstance(resp, list):
                rows.extend(resp)
                break
            else:
                break
    except Exception:
        return []

    # Aggregate: keep the max diff per pack per day (mirrors the report logic).
    day_map: dict = {}
    for r in rows:
        if (r.get("registration_number") or "").upper() != reg:
            continue
        dt = r.get("dt") or r.get("date") or ""
        if not dt:
            continue
        if dt not in day_map:
            day_map[dt] = {"a": 0.0, "b": 0.0, "c": 0.0}
        for p in ("a", "b", "c"):
            v = _f(r.get(f"pack_{p}_diff"))
            if v is not None and v > day_map[dt][p]:
                day_map[dt][p] = v

    out = [
        {"date": dt, "a_diff": round(d["a"], 4), "b_diff": round(d["b"], 4), "c_diff": round(d["c"], 4)}
        for dt, d in day_map.items()
        if d["a"] > 0 or d["b"] > 0 or d["c"] > 0
    ]
    out.sort(key=lambda x: x["date"])
    return out


def _fetch_soc_jump_drop_history(spv, reg, start_date, end_date):
    """Per-day SoC jump/drop event counts for one vehicle.

    Uses the same data source + processing as the SoC Jumps & Drops report
    (reports.services.soc_jumps_and_drops_service) so the dashboard chart stays
    consistent with that report.
    """
    from reports.services.soc_jumps_and_drops_service import (
        fetch_soc_jumps_and_drops,
        process_soc_data,
    )

    base_params = {
        "spv": spv,
        "start_date": start_date.strftime("%Y-%m-%d"),
        "end_date": end_date.strftime("%Y-%m-%d"),
    }
    if spv and spv.upper() == "ULTRATECH":
        base_params["vendor"] = "intangles"

    merged = {"data": []}
    next_cursor = None
    try:
        while True:
            params = dict(base_params)
            if next_cursor:
                params["cursor"] = next_cursor
            resp = fetch_soc_jumps_and_drops(**params)
            if not resp:
                break
            if isinstance(resp, dict):
                merged["data"].extend(resp.get("data", []) or [])
                pg = resp.get("pagination", {}) or {}
                if not pg.get("has_next"):
                    break
                next_cursor = pg.get("next_cursor")
                if not next_cursor:
                    break
            elif isinstance(resp, list):
                merged["data"].extend(resp)
                break
            else:
                break
    except Exception:
        return []

    events = process_soc_data(merged).get("events", []) or []

    # Filter to this vehicle and bucket jump/drop counts per calendar day.
    per_day = {}
    for ev in events:
        if reg and (ev.get("registration_number") or "").upper() != reg:
            continue
        et = str(ev.get("event_type") or "").lower()
        if et not in ("jump", "drop"):
            continue
        tb = ev.get("time_before")
        if not tb:
            continue
        day = str(tb).split("T")[0].split(" ")[0][:10]
        if not day:
            continue
        bucket = per_day.setdefault(day, {"jumps": 0, "drops": 0})
        if et == "jump":
            bucket["jumps"] += 1
        else:
            bucket["drops"] += 1

    out = [{"date": d, "jumps": v["jumps"], "drops": v["drops"]} for d, v in per_day.items()]
    out.sort(key=lambda x: x["date"])
    return out


def _fetch_intervention_logs(reg, days=None, limit=None):
    """Battery intervention logs for the vehicle, most recent first.

    `days` is an optional narrowing filter for future callers — the tear
    sheet itself wants the complete history, not a recent window. `limit`
    is still respected so callers can cap the response size.
    """
    qs = BatteryInterventionLog.objects.filter(vehicle_number=reg)
    if days is not None:
        end = date.today()
        start = end - timedelta(days=days)
        qs = qs.filter(issue_reported_date__gte=start, issue_reported_date__lte=end)
    qs = qs.order_by("-issue_reported_date")
    if limit is not None:
        qs = qs[:limit]
    out = []
    for log in qs:
        out.append({
            "issue_id": log.issue_id,
            "reported_date": log.issue_reported_date.isoformat() if log.issue_reported_date else None,
            "resolved_date": log.issue_resolved_date.isoformat() if log.issue_resolved_date else None,
            "issue": log.issue or "",
            "severity": log.severity or "",
            "alarm_type": log.alarm_type or "",
            "status": log.status or "",
            "downtime_hours": log.downtime_hours,
        })
    return out


def _fetch_soh_snapshot(reg, project):
    """Latest SOH + odometer snapshot for one vehicle.

    Pulled from /analytics/daily-soh/all-soh (the same source the SOH health
    overview table uses), which carries odometer + health_status alongside SOH.
    """
    try:
        from battery.services.voltrack_api_service import VoltrackAPIService
        vendor = SPV_VENDOR_MAP.get(project, "intangles")
        resp = VoltrackAPIService().get_all_vehicle_soh_latest(
            spv=project, vendor=vendor, registration_number=reg, limit=50,
        )
    except Exception:
        return None

    rows = resp.get("data", []) if isinstance(resp, dict) else (resp or [])
    match = None
    for r in rows:
        if (r.get("registration_number") or "").upper() != reg:
            continue
        if match is None or str(r.get("dt", "")) > str(match.get("dt", "")):
            match = r
    if not match:
        return None
    return {
        "soh": _f(match.get("soh")),
        "odometer": _f(match.get("odometer")),
        "health_status": match.get("health_status"),
        "depot": match.get("depot"),
        "company_name": match.get("company_name"),
        "spv": match.get("spv"),
        "dt": match.get("dt"),
    }


def _fetch_low_soc_events(project, reg, start_date, end_date, limit=25):
    """Low-SOC sessions for one vehicle in the date range (best-effort)."""
    try:
        from alarms.services.low_soc_alarms_service import fetch_low_soc_sessions
        vendor = SPV_VENDOR_MAP.get(project, "intangles")
        resp = fetch_low_soc_sessions(
            vendor=vendor,
            spv=project,
            start_date=start_date.strftime("%Y-%m-%d"),
            end_date=end_date.strftime("%Y-%m-%d"),
            registration_number=reg,
        ) or {}
        rows = resp.get("data", []) or []
    except Exception:
        return []

    out = []
    for r in rows:
        if (r.get("registration_number") or "").upper() != reg:
            continue
        min_soc = r.get("minimum_soc")
        if min_soc is None:
            min_soc = r.get("min_soc")
        out.append({
            "start_time": r.get("start_time", ""),
            "end_time": r.get("end_time", ""),
            "duration": r.get("duration", ""),
            "min_soc": _f(min_soc),
            "lowest_soc_time": r.get("lowest_soc_time", ""),
            "readings_count": r.get("readings_count"),
        })
    out.sort(key=lambda x: str(x["start_time"]), reverse=True)
    return out[:limit]


def _fetch_mileage_history(project, reg, start_date, end_date):
    """Per-day distance (km) for one vehicle, from the fleet-mileage data source
    (/analytics/soc-discharge — the same source the Fleet Mileage page uses)."""
    try:
        from battery.views.battery_fleet_mileage import _fetch_fleet_mileage_data
        raw = _fetch_fleet_mileage_data(project, start_date, end_date) or {}
        rows = raw.get("data", []) or []
    except Exception:
        return []
    out = []
    for r in rows:
        if (r.get("registration_number") or "").upper() != reg:
            continue
        km = _f(r.get("distance_km"))
        if km is None:
            continue
        out.append({"date": r.get("dt", ""), "km": round(km, 2)})
    out.sort(key=lambda x: x["date"])
    return out


DTC_LOOKBACK_DAYS = 7


def _fetch_dtc_summary(reg, project, days=DTC_LOOKBACK_DAYS):
    """Per-DTC-code summary for one vehicle (rows for the tear-sheet table).

    Uses the events-summary API (one row per dtc_code with first/last
    occurrence) merged with the dtc-alarm-counts API for occurrence counts.
    The two upstream calls are independent and run in parallel.
    """
    try:
        from vehicle.service.webhook_Service import (
            fetch_dtc_alarm_counts,
            fetch_events_summary,
        )
        vendor = SPV_VENDOR_MAP.get(project, "intangles")
        # IST window, matching the DTC Alerts page
        end = datetime.now(IST).date()
        start = end - timedelta(days=days)
        sd, ed = start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

        with ThreadPoolExecutor(max_workers=2) as ex:
            summary_future = ex.submit(
                fetch_events_summary,
                vendor=vendor, spv=project, vehicle_number=reg,
                start_date=sd, end_date=ed, page_size=1000,
            )
            counts_future = ex.submit(
                fetch_dtc_alarm_counts,
                vendor=vendor, spv=project, vehicle_number=reg,
                start_date=sd, end_date=ed,
            )
            summary_resp = summary_future.result()
            counts_resp  = counts_future.result()
    except Exception:
        return []

    counts_by_code = {}
    if counts_resp.get("success"):
        raw = counts_resp.get("data", {})
        raw_results = raw.get("results", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        for item in raw_results:
            code = item.get("dtc_code") or item.get("code") or ""
            if code:
                counts_by_code[code] = item.get("count", 0)

    # Same severity normalisation as the DTC Alerts page (Major/Minor → High/Low)
    sev_alias = {"Major": "High", "Minor": "Low"} if vendor == "intangles" else {}

    rows = []
    if summary_resp.get("success"):
        for a in summary_resp.get("results", []) or []:
            sev  = (a.get("severity") or "").strip().title()
            code = a.get("dtc_code") or ""
            rows.append({
                "dtc_code":         code,
                "description":      a.get("description") or a.get("name") or "",
                "severity":         sev_alias.get(sev, sev),
                "system":           a.get("system") or a.get("subsystem") or "",
                "first_occurrence": a.get("first_occurrence") or "",
                "last_occurrence":  a.get("last_occurrence") or "",
                "count":            counts_by_code.get(code),
            })

    # Critical/High first (severity priority), and within each severity the
    # alarms seen TODAY come before older ones, then count desc.
    today_str = end.isoformat()
    sev_ord = {"Critical": 0, "High": 1, "Medium": 2, "Med": 2, "Low": 3}
    rows.sort(key=lambda r: (
        sev_ord.get(r["severity"], 4),
        0 if str(r["last_occurrence"])[:10] == today_str else 1,
        -(r["count"] or 0),
    ))
    return rows


def _fetch_vehicle_meta(reg, project):
    """Light metadata from the Vehicle master table (best-effort)."""
    try:
        
        v = (
            Vehicle.objects.filter(registration_number__iexact=reg)
            .select_related("model")
            .prefetch_related("model__images")
            .first()
        )
        if not v:
            return None
        model_name = None
        try:
            model_name = v.model.name if v.model and hasattr(v.model, "name") else None
        except Exception:
            model_name = None
        # Per-vehicle image from the vehicle master (same source as the
        # vehicles detail page: model_type -> images).
        image_url = None
        try:
            if v.model:
                img = v.model.images.first()
                if img and img.image:
                    image_url = img.image.url
        except Exception:
            image_url = None
        return {
            "depot": v.depot,
            "project_name": v.project_name,
            "company_name": v.company_name,
            "vehicle_type": v.vehicle_type,
            "vehicle_category": v.vehicle_category,
            "length": v.length,
            "battery_type": v.battery_type,
            "battery_capacity": v.battery_capacity,
            "model_name": model_name,
            "image_url": image_url,
            "registration_date": v.vehicle_registration_date.isoformat() if v.vehicle_registration_date else None,
        }
    except Exception:
        return None


@login_required
@spv_override_allowed
def vehicle_dashboard_extras_api(request):
    """JSON bundle: efficiency + voltage history, intervention logs, vehicle meta."""
    reg = request.GET.get("registration_number", "").strip().upper()
    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    selected_project = (
        normalize_project_code(request.GET.get("spv"))
        or normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )

    # Optional time-range filter (24h / 7d / 30d / 90d / Lifetime / Custom).
    # `days` selects a rolling window; explicit start/end override it. Defaults
    # to the historical 15-day window so existing callers are unaffected.
    days = _coerce_days(request.GET.get("days"), default=HISTORY_DAYS)
    end_dt = date.today()
    start_dt = end_dt - timedelta(days=max(days, 1) - 1)
    custom_start = _parse_date_param(request.GET.get("start_date"))
    custom_end = _parse_date_param(request.GET.get("end_date"))
    if custom_start:
        start_dt = custom_start
    if custom_end:
        end_dt = custom_end

    # Low-SOC events are always reported over a fixed recent window (last 15
    # days) independent of the chart time-range filter.
    low_soc_start = date.today() - timedelta(days=HISTORY_DAYS)
    low_soc_end = date.today()

    # Run the external API calls + the DB query in parallel.
    with ThreadPoolExecutor(max_workers=8) as ex:
        f_eff = ex.submit(_fetch_efficiency_history, selected_project, reg, start_dt, end_dt)
        f_volt = ex.submit(_fetch_voltage_history, selected_project, reg, start_dt, end_dt)
        f_socjd = ex.submit(_fetch_soc_jump_drop_history, selected_project, reg, start_dt, end_dt)
        f_mileage = ex.submit(_fetch_mileage_history, selected_project, reg, start_dt, end_dt)
        f_logs = ex.submit(_fetch_intervention_logs, reg, limit=INTERVENTION_LOGS_MAX)
        f_snap = ex.submit(_fetch_soh_snapshot, reg, selected_project)
        f_lowsoc = ex.submit(_fetch_low_soc_events, selected_project, reg, low_soc_start, low_soc_end)
        f_imbal = ex.submit(_fetch_cell_imbalance_history, selected_project, reg, start_dt, end_dt)
        try: eff = f_eff.result()
        except Exception: eff = []
        try: volt = f_volt.result()
        except Exception: volt = []
        try: soc_jd = f_socjd.result()
        except Exception: soc_jd = []
        try: mileage = f_mileage.result()
        except Exception: mileage = []
        try: logs = f_logs.result()
        except Exception: logs = []
        try: soh_snapshot = f_snap.result()
        except Exception: soh_snapshot = None
        try: low_soc_events = f_lowsoc.result()
        except Exception: low_soc_events = []
        try: cell_imbalance = f_imbal.result()
        except Exception: cell_imbalance = []

    meta = _fetch_vehicle_meta(reg, selected_project)

    eff_avg = (
        round(sum(r["kwh_per_km"] for r in eff) / len(eff), 2) if eff else None
    )
    total_km = round(sum(r["km"] for r in eff), 1) if eff else None
    total_kwh = round(sum(r["kwh"] for r in eff), 1) if eff else None
    latest_delta = volt[-1]["delta"] if volt else None
    open_issues = sum(1 for l in logs if (l["status"] or "").lower() not in ("closed", "resolved"))

    return JsonResponse({
        "success": True,
        "registration_number": reg,
        "spv": selected_project,
        "days": days,
        "range": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
        "meta": meta,
        "soh_snapshot": soh_snapshot,
        "low_soc_events": low_soc_events,
        "efficiency_history": eff,
        "voltage_history": volt,
        "cell_imbalance_history": cell_imbalance,
        "soc_jump_drop_history": soc_jd,
        "mileage_history": mileage,
        "intervention_logs": logs,
        "summary": {
            "avg_efficiency_15d": eff_avg,
            "total_km_15d": total_km,
            "total_kwh_15d": total_kwh,
            "latest_voltage_delta": latest_delta,
            "recent_issues": len(logs),
            "open_issues": open_issues,
        },
    })


@login_required
@spv_override_allowed
def vehicle_dashboard_cell_imbal_api(request):
    """JSON: per-day per-pack cell voltage imbalance for one vehicle.

    Independent date-range endpoint so the Cell Voltage Imbalance chart can
    use a different window from the Battery Voltage Range chart.
    """
    reg = request.GET.get("registration_number", "").strip().upper()
    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    selected_project = (
        normalize_project_code(request.GET.get("spv"))
        or normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )

    days = _coerce_days(request.GET.get("days"), default=7)
    end_dt = date.today()
    start_dt = end_dt - timedelta(days=max(days, 1) - 1)

    rows = _fetch_cell_imbalance_history(selected_project, reg, start_dt, end_dt)
    return JsonResponse({
        "success": True,
        "registration_number": reg,
        "days": days,
        "range": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
        "cell_imbalance_history": rows,
    })


# ─────────────────────────── Time-range helpers ─────────────────────────────────

# Named ranges the tear-sheet time filter can request. "lifetime" is capped so
# we never ask the upstream APIs for an unbounded window.
_RANGE_DAYS = {
    "24h": 1,
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "lifetime": 1825,  # ~5 years
}
_MAX_RANGE_DAYS = 1825


def _coerce_days(raw, default):
    """Turn a `days` query param (named range or integer) into a day count."""
    if raw is None or raw == "":
        return default
    key = str(raw).strip().lower()
    if key in _RANGE_DAYS:
        return _RANGE_DAYS[key]
    try:
        return max(1, min(int(float(key)), _MAX_RANGE_DAYS))
    except (ValueError, TypeError):
        return default


def _parse_date_param(raw):
    """Parse a YYYY-MM-DD query param into a date, or None."""
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


# ─────────────────────────── Enriched search ────────────────────────────────────

@login_required
@spv_override_allowed
def vehicle_dashboard_search_api(request):
    """JSON: enriched vehicle suggestions for the tear-sheet search box.

    Scoped to the user's active project (the RBAC middleware guarantees the
    session project is one the user may access), so results never leak vehicles
    outside the authorised fleet. Each row carries the identifiers the spec asks
    the dropdown to show: registration number, VIN, fleet, model and a last
    updated timestamp.
    """
    from ..services.vehicle_number_suggestion_service import VehicleNumberSuggestionService

    q = request.GET.get("q", "").strip()
    if not q:
        return JsonResponse({"success": True, "results": [], "count": 0})

    selected_project = (
        normalize_project_code(request.GET.get("spv"))
        or normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )
    try:
        limit = min(int(request.GET.get("limit", 10)), 25)
    except (ValueError, TypeError):
        limit = 10

    try:
        results = VehicleNumberSuggestionService.get_enriched_suggestions(
            search_query=q, project_name=selected_project, limit=limit
        )
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)[:200], "results": []}, status=500)

    return JsonResponse({
        "success": True,
        "results": results,
        "count": len(results),
        "spv": selected_project,
    })


@login_required
def vehicle_dashboard_global_search_api(request):
    """JSON: cross-project vehicle search for the sidebar global tear-sheet box.

    Unlike ``vehicle_dashboard_search_api`` this is NOT limited to the active
    project — a registration number is unique, so it resolves to whichever
    project owns the vehicle. Results are still restricted to the projects the
    user may access (superusers see everything). Each row carries a ready-to-use
    tear-sheet URL, prefixed with the vehicle's own project so the page opens in
    the right context.
    """
    from ..services.vehicle_number_suggestion_service import VehicleNumberSuggestionService
    from ..services.rbacService import RBACService

    q = request.GET.get("q", "").strip()
    if not q:
        return JsonResponse({"success": True, "results": [], "count": 0})

    # Restrict to the projects this user can access. This mirrors the project
    # selector / RBAC context, which enforces access for EVERYONE (no superuser
    # bypass), so the global search never surfaces vehicles from projects the
    # user can't open. A user with no group resolves to an empty list.
    allowed_projects = [p.name for p in RBACService.get_user_projects(request.user)]

    try:
        limit = min(int(request.GET.get("limit", 10)), 25)
    except (ValueError, TypeError):
        limit = 10

    try:
        rows = VehicleNumberSuggestionService.get_global_suggestions(
            search_query=q, allowed_projects=allowed_projects, limit=limit
        )
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)[:200], "results": []}, status=500)

    base = reverse("dashboard:vehicle_dashboard")
    for r in rows:
        proj = normalize_project_code(r.get("project_name")) or r.get("project_name") or ""
        url = build_project_prefixed_path(base, proj) if proj else base
        sep = "&" if "?" in url else "?"
        r["url"] = f"{url}{sep}registration_number={r['registration_number']}"

    # No accessible match: if this exact registration exists in a project the
    # user cannot access, tell them it's restricted rather than "not found".
    restricted = False
    restricted_reg = ""
    if not rows:
        other = (
            Vehicle.objects.filter(registration_number__iexact=q)
            .exclude(project_name__in=allowed_projects)
            .first()
        )
        if other is not None:
            restricted = True
            restricted_reg = other.registration_number

    return JsonResponse({
        "success": True,
        "results": rows,
        "count": len(rows),
        "restricted": restricted,
        "restricted_reg": restricted_reg,
    })


# ─────────────────────────── Alerts / alarms summary ────────────────────────────

@login_required
@spv_override_allowed
def vehicle_dashboard_alerts_summary_api(request):
    """JSON: per-vehicle alert counts (active / acknowledged / historical).

    Active + severity breakdown come from the alert webhook feed; acknowledged
    counts come from the locally recorded user actions. Drill-down is handled in
    the template via the existing alerts page link.
    """
    reg = request.GET.get("registration_number", "").strip().upper()
    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    selected_project = (
        normalize_project_code(request.GET.get("spv"))
        or normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )
    vendor, _spv = _twins_params(selected_project)

    severity = {"critical": 0, "high": 0, "major": 0, "minor": 0}
    total = 0
    try:
        from vehicle.service.webhook_Service import fetch_alerts
        resp = fetch_alerts(vendor=vendor, spv=selected_project, vehicle_number=reg)
        if resp.get("success"):
            total = resp.get("count", 0) or 0
            for a in resp.get("results", []) or []:
                key = (a.get("severity") or "").strip().lower()
                if key in severity:
                    severity[key] += 1
    except Exception:
        pass

    acknowledged = 0
    try:
        from livetracker.models.alert_record import LiveTrackerAlertAction
        acknowledged = LiveTrackerAlertAction.objects.filter(
            vehicle_no=reg, action_type=LiveTrackerAlertAction.ActionType.ACKNOWLEDGED
        ).count()
    except Exception:
        acknowledged = 0

    on_page = severity["critical"] + severity["high"] + severity["major"] + severity["minor"]
    active = max((total or on_page) - acknowledged, 0)

    return JsonResponse({
        "success": True,
        "registration_number": reg,
        "spv": selected_project,
        "active": active,
        "acknowledged": acknowledged,
        "historical": total or on_page,
        "severity": severity,
    })


# ─────────────────────────── DTC summary ────────────────────────────────────────

@login_required
@spv_override_allowed
def vehicle_dashboard_dtc_summary_api(request):
    """JSON: per-vehicle DTC overview for the last 7 days.

    Both the side-panel counts (total, top codes) and the table rows are
    derived from the same _fetch_dtc_summary call so they always agree.
    """
    reg = request.GET.get("registration_number", "").strip().upper()
    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    selected_project = (
        normalize_project_code(request.GET.get("spv"))
        or normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )

    rows = _fetch_dtc_summary(reg, selected_project)

    # Side-panel top codes from the same summary rows (already sorted by
    # severity, count desc). Total = event occurrences when counts are
    # available, otherwise the number of alarm types.
    codes = [
        {"code": r["dtc_code"], "name": r["description"], "count": r["count"] or 0}
        for r in rows if r["dtc_code"]
    ]
    total = sum(c["count"] for c in codes) or len(codes)

    return JsonResponse({
        "success": True,
        "registration_number": reg,
        "spv": selected_project,
        "total": total,
        "open": total,
        "codes": codes[:8],
        "events": rows,
    })
