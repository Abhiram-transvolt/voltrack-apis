"""Which pages have data for a project: small read-only requests to every API the pages use.

The result is per page, in the app's own words; API names are never shown to the user.
"""
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, timedelta

import requests
from django.conf import settings

from dashboard import spv_registry as reg
from reports.views.speed_violation import SPEED_VIOLATION_API_URL
from vehicle.service.webhook_Service import _ist_day_to_utc

TIMEOUT = 20
DEADLINE = 30             # the whole check answers by now, with what it has
DAYS = 7
NO_VEHICLE = "XX00XX0000"    # well formed, so spv and vendor are still validated

# (page, ((part of the page, data source), ...), feature the project needs for the page to show it)
PAGES = (
    ("Home page summary", (("Battery health", "soh_all"), ("Energy", "energy"), ("High temperature", "high_temp")), None),
    ("Vehicle Dashboard", (("Energy", "energy"), ("Voltage", "voltage"), ("Cell voltage", "voltage_diff"),
                           ("Battery health", "soh_all"), ("Live data", "live_obd")), None),
    ("Live Tracker", (("Positions", "positions"), ("Vehicle trail", "trail")), None),
    ("Global Tracker", (("Positions", "positions"), ("Vehicle trail", "combined")), "globaltracker"),
    ("Vehicle Timestamps (live unavailable vehicles)", (("Current status", "timestamps"),), None),
    ("Live Fleet Alerts", (("Alerts", "live_alerts"),), None),
    ("Fleet Mileage", (("Distance", "mileage"),), None),
    ("Energy Consumption", (("Energy", "energy"),), None),
    ("Battery Health (SOH)", (("Daily", "soh_daily"), ("Latest", "soh_all"), ("Per vehicle", "soh_vehicle")), "soh"),
    ("Temperature & SOC vs Time", (("Today", "temp_today"), ("Past dates", "battery_history")), None),
    ("Full-day Temperature and Voltage reports", (("Readings", "battery_history"),), None),
    ("Motor Temperature vs Time", (("Readings", "motor_history"),), None),
    ("Fleet Motor Temperature", (("Readings", "motor_fleet"),), None),
    ("High Temperature (page, report and alarms)", (("Events", "high_temp"),), None),
    ("Temperature Differential report", (("Events", "temp_diff"),), None),
    ("Voltage Differential report", (("Events", "voltage_diff"),), "cell_voltage"),
    ("Min / Max Voltage and voltage alarms", (("Readings", "voltage"),), None),
    ("Pack SOC Imbalance", (("Events", "soc_imbalance"),), None),
    ("Pack Voltage Imbalance", (("Events", "pack_voltage"),), None),
    ("Low SOC sessions (report and alarms)", (("Sessions", "low_soc"),), None),
    ("SOC Jumps & Drops report", (("Events", "soc_jumps_report"),), None),
    ("SOC Jumps & Drops (battery menu)", (("Events", "soc_jumps_page"),), None),
    ("Speed Violations", (("Events", "speed"),), None),
    ("DTC Alerts", (("Faults", "dtc"),), "dtc"),
)


def _base(value, default=""):
    return (value or default).rstrip("/")


def _twins():
    return _base(getattr(settings, "TWINS_API_URL", ""), "https://twins.transvolt.org/")


def _twins_headers():
    return {"Authorization": f"Bearer {getattr(settings, 'TWINS_API_TOKEN', '') or ''}"}


def _sources(spv, config, twins_spv, vehicle):
    """{source: [(url, params, headers), ...]} with the values the pages themselves send."""
    api = _base(getattr(settings, "VOLTRACK_API_BASE_URL", ""))
    processed = {"x-api-key": getattr(settings, "PROCESSED_API_TOKEN", "") or ""}
    raw = {"X-API-KEY": getattr(settings, "VOLTRACK_API_TOKEN", "") or ""}
    today = date.today()
    dates = {"start_date": str(today - timedelta(days=DAYS)), "end_date": str(today)}
    base = {"spv": spv, "vendor": config.vendor}
    soh = {"spv": spv, "vendor": config.soh_api_vendor or config.soh_vendor}
    live = {"spv": twins_spv, "vendor": config.vendor}
    one = {**base, **dates, "registration_number": vehicle}

    def analytics(name, params):
        return [(f"{api}/analytics/{name}", params, processed)]

    def twins(name, params):
        return [(f"{_twins()}/{name}", params, _twins_headers())]

    ranged = {**base, **dates}
    battery = "raw-parsed/bms-raw-parsed" if config.bms_api == reg.BMS_RAW_PARSED else "bms/updated"
    report_jumps = {"spv": spv, **dates}
    if config.soc_jumps_vendor:
        report_jumps["vendor"] = config.soc_jumps_vendor
    dtc = {"spv": spv, "vendor": config.alerts_vendor or config.vendor, "page_size": 1,
           "start_date": _ist_day_to_utc(dates["start_date"]), "end_date": _ist_day_to_utc(dates["end_date"], end=True)}

    return {
        "mileage": analytics("daily-distance-baseline", ranged),
        "energy": analytics("soc-discharge", ranged),
        "low_soc": analytics("low-soc-sessions", ranged),
        "speed": [(SPEED_VIOLATION_API_URL, ranged, processed)],
        "soc_jumps_report": analytics("soc-jump-drop", report_jumps),
        "soc_jumps_page": analytics("soc-jump-drop", {**ranged, "vendor": config.soc_jumps_vendor or "intangles"}),
        "high_temp": analytics("high-temperature", ranged),
        "motor_fleet": analytics("motor-temperature", ranged),
        "voltage": analytics("battery-voltage", ranged),
        "voltage_diff": analytics("voltage-differential", ranged),
        "temp_diff": analytics("temperature-differential", ranged),
        "soc_imbalance": analytics("soc-imbalance", ranged),
        "pack_voltage": analytics("pack-voltage-imbalance", ranged),
        "soh_daily": analytics("daily-soh", {**soh, **dates}),
        "soh_all": analytics("daily-soh/all-soh", soh),
        # Projects on the newer SOH service ask it for one vehicle; the others use the older one.
        "soh_vehicle": analytics("daily-soh" if config.soh_new_api else "vehicle-soh-daily",
                                 {**soh, **dates, "registration_number": vehicle}),
        "live_alerts": analytics("livealerts", {**base, "rule": "SOCLow"}),
        "battery_history": [(f"{api}/{battery}", one, raw)],
        # Projects with no raw motor readings show a daily maximum from the analytics service instead.
        "motor_history": [(f"{api}/analytics/motor-temperature", one, processed)] if config.motor_temp_daily
                         else [(f"{api}/raw-parsed/mcu-raw-parsed", one, raw)],
        "timestamps": [(f"{_twins()}/live-unavailable-vehicles", {"spv": twins_spv, "vendor": vendor}, _twins_headers())
                       for vendor in config.timestamp_vendors or (config.vendor,)],
        "positions": twins("latest_points", {**live, "limit": 5}),
        "live_obd": twins("latest_points_obd", live),
        "temp_today": twins("fetch_temp_soc", {**live, "registration_number": vehicle, "page_size": 5}),
        "trail": twins("fetch_points", {**live, "registration_number": vehicle, "page_size": 5}),
        "combined": twins("fetch_combined", {**live, "registration_number": vehicle}),
        "dtc": [(f"{_base(getattr(settings, 'WEBHOOK_URL_ALERT', ''))}/events", dtc,
                 {"Authorization": f"Bearer {getattr(settings, 'WEBHOOK_URL_ALERT_KEY', '') or ''}"})],
    }


def _has_rows(body):
    if isinstance(body, dict):
        body = next((body[k] for k in ("data", "results", "vehicles") if k in body), [])
    if isinstance(body, dict):                    # {vehicle number: readings}
        return any(body.values())
    return bool(body)


def _ask(spec):
    """One request -> (status, reason), status being data / empty / rejected / unreachable."""
    url, params, headers = spec
    try:
        response = requests.get(url, params=params, headers=headers, timeout=TIMEOUT)
        body = response.json()
    except Exception:
        return "unreachable", "did not answer"
    if response.status_code == 200:
        return ("data", "has data") if _has_rows(body) else ("empty", "no records")
    message = str(body.get("detail") or body.get("error") or "") if isinstance(body, dict) else ""
    if response.status_code in (400, 422) and "registration_number" in message.lower():
        return "unreachable", "vehicle number not accepted"
    if response.status_code in (400, 404) and "vendor" in message.lower():
        return "rejected", "vendor not accepted yet"
    if response.status_code in (400, 404) and "spv" in message.lower():
        return "rejected", "project name not accepted yet"
    return "unreachable", f"could not be checked (error {response.status_code})"


def _best(results):
    """One source asked in several ways (one vendor each) counts as its best answer."""
    order = ("data", "empty", "rejected", "unreachable")
    return min(results, key=lambda result: order.index(result[0]))


def _a_vehicle(twins_spv, vendor):
    try:
        response = requests.get(f"{_twins()}/latest_points", headers=_twins_headers(), timeout=8,
                                params={"spv": twins_spv, "vendor": vendor, "limit": 5})
        vehicles = response.json().get("vehicles") or {}
        return next((number for number, points in vehicles.items() if points), NO_VEHICLE)
    except Exception:
        return NO_VEHICLE


def _page_result(page, parts, feature, config, answers, note_features):
    found = [(label, answers[source]) for label, source in parts]
    statuses = [status for _, (status, _) in found]
    if all(s == "data" for s in statuses):
        status = "data"
    elif "data" in statuses:
        status = "partial"
    else:
        status = next(s for s in ("rejected", "unreachable", "empty") if s in statuses)
    reasons = {reason for _, (_, reason) in found}
    if len(reasons) == 1:
        detail = reasons.pop()
    else:
        detail = "; ".join(f"{label}: {reason}" for label, (_, reason) in found)
    detail = detail[0].upper() + detail[1:] + "."
    if note_features and feature and feature not in config.features:
        detail += " This feature is not ticked for the project."
    return {"page": page, "status": status, "detail": detail, "feature": feature}


def clean_vehicle_number(value):
    """'cg04 ab 1234' -> 'CG04AB1234'; "" when blank or not a vehicle number."""
    number = (value or "").upper().replace(" ", "")
    return number if re.fullmatch(r"[A-Z0-9-]{4,20}", number) else ""


def iter_project_data(spv, config, twins_spv, vehicle="", note_features=True):
    """Each page's result as soon as everything it uses has answered (so not in PAGES order).

    ``vehicle``: the number used where a page asks about one vehicle; picked for you when blank.
    """
    vehicle = vehicle or _a_vehicle(twins_spv, config.vendor)
    sources = _sources(spv, config, twins_spv, vehicle)
    pool = ThreadPoolExecutor(max_workers=16)
    try:
        pending = {name: [pool.submit(_ask, spec) for spec in specs] for name, specs in sources.items()}
        running = {future for futures in pending.values() for future in futures}
        end = time.monotonic() + DEADLINE
        late = ("unreachable", "took too long to answer; check again")
        waiting = list(PAGES)
        while waiting:
            _, running = wait(running, timeout=max(0, end - time.monotonic()), return_when=FIRST_COMPLETED)
            expired = time.monotonic() >= end
            for entry in list(waiting):
                page, parts, feature = entry
                if not expired and any(f in running for _, source in parts for f in pending[source]):
                    continue
                answers = {source: _best([f.result() if f.done() else late for f in pending[source]])
                           for _, source in parts}
                waiting.remove(entry)
                yield _page_result(page, parts, feature, config, answers, note_features)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)      # do not hold the page for the slow ones


def vendor_refused(results):
    """True when a page was refused because of the vendor (not the project name)."""
    return any("vendor not accepted" in result["detail"].lower() for result in results)


def suggest_vendors(spv, twins_spv, tried):
    """Known vendors that return data for this project name, when the one given was refused.

    Only an answer with records counts: a wrong vendor can still reply "200, nothing".
    """
    candidates = sorted({config.vendor for config in reg.SPV_REGISTRY.values()} - {tried})
    api = _base(getattr(settings, "VOLTRACK_API_BASE_URL", ""))
    processed = {"x-api-key": getattr(settings, "PROCESSED_API_TOKEN", "") or ""}
    today = date.today()
    dates = {"start_date": str(today - timedelta(days=DAYS)), "end_date": str(today)}

    def tries(vendor):
        return [(f"{api}/analytics/daily-distance-baseline", {"spv": spv, "vendor": vendor, **dates}, processed),
                (f"{_twins()}/latest_points", {"spv": twins_spv, "vendor": vendor, "limit": 1}, _twins_headers())]

    pool = ThreadPoolExecutor(max_workers=8)
    try:
        asked = {vendor: [pool.submit(_ask, spec) for spec in tries(vendor)] for vendor in candidates}
        wait([f for futures in asked.values() for f in futures], timeout=12)
        return [vendor for vendor, futures in asked.items()
                if any(f.done() and f.result()[0] == "data" for f in futures)]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def in_page_order(results):
    order = [page for page, _, _ in PAGES]
    return sorted(results, key=lambda result: order.index(result["page"]))


def check_project_data(spv, config, twins_spv, vehicle="", note_features=True):
    """Every page's result, once all of them are in."""
    return in_page_order(iter_project_data(spv, config, twins_spv, vehicle, note_features))
