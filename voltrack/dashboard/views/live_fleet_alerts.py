"""
Live Fleet Alerts — a single dashboard surfacing fleet-wide faults from the
TWINS `latest_points_obd` feed (Live tab), the `livealerts` feed and the DTC
events API (Live + 24 Hours tabs).

Categories: High Temperature, Low SOC, Speed Violation, SOC Imbalance, Pack
Voltage Imbalance and DTC. Each is returned in a uniform shape so the frontend
renders a bar chart + table (with per-row timeline/pack dropdowns) + download.

Live tab   — current fleet state from latest_points_obd (temp/soc/speed/
             imbalance/voltage) plus the last hour of DTC events.
24 Hours   — the livealerts feed (High Temp, Low SOC, Overspeed, Pack SOC
             Imbalance and Pack Voltage Imbalance) plus 24 h of DTC events.

Each source degrades independently: a failing feed yields an empty category
rather than breaking the page. Only a total failure surfaces a generic error.
"""

import contextvars
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from dashboard.services import swr_cache
from dashboard.services.project_access import spv_override_allowed
from django.shortcuts import render

from vehicle.vendor_spv_list import SPV_VENDOR_MAP
from vehicle.service.webhook_Service import fetch_alerts_page
from dashboard.services.live_obd_service import (
    compute_live_alerts,
    compute_fleet_extra_alerts,
    extract_max_temp,
    extract_min_soc,
    SPEED_THRESHOLD,
    SOC_IMBALANCE_THRESHOLD,
    PACK_VOLTAGE_IMBALANCE_THRESHOLD,
)

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
LIVE_ALERTS_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/livealerts"
_TS_FMT = "%d %b %Y, %I:%M %p"

# The 24-hour and DTC data change slowly and are slow to fetch (several upstream calls, up to
# 20 pages of events), so each answer is reused for a couple of minutes and refreshed in the
# background after that. See services/swr_cache.py.
SLOW_FRESH_SECONDS = 120
SLOW_STALE_SECONDS = 1800   # kept this long, to fall back on when upstream fails
SLOW_MAX_STALE_SECONDS = 900  # oldest answer still shown while a refresh runs
UPSTREAM_TIMEOUT_SECONDS = 15
# DTC events: up to 20 pages. Each page and the whole fetch get a hard limit, so the refresh lock
# (DTC_LOCK_SECONDS) always outlives the fetch and a request never outruns gunicorn's 120 s timeout.
DTC_PAGE_TIMEOUT_SECONDS = 20
DTC_TOTAL_DEADLINE_SECONDS = 50
DTC_LOCK_SECONDS = DTC_TOTAL_DEADLINE_SECONDS + DTC_PAGE_TIMEOUT_SECONDS + 10
DTC_WAIT_SECONDS = 45
DTC_LIVE_MAX_STALE_SECONDS = 180  # for the 1-hour (Live) window


def _temp_severity(val):
    if val is None:
        return "normal"
    if val >= 40:
        return "critical"
    if val >= 35:
        return "warning"
    return "normal"


def _soc_severity(val):
    if val is None:
        return "normal"
    if val <= 10:
        return "critical"
    if val <= 20:
        return "warning"
    return "normal"


def _epoch_ms_to_ist_str(ts):
    try:
        if ts is None:
            return None
        return datetime.fromtimestamp(int(ts) / 1000, IST).strftime(_TS_FMT)
    except (ValueError, TypeError, OSError):
        return None


def _empty_category(available=True):
    return {"available": available, "vehicles": [], "snapshot": [], "count": 0}


def _first_not_none(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


# Per-metric behaviour for the 24h livealerts aggregation. `pack_field` marks
# the spread metrics (PackSOCImbalance / PackVoltageImbalance), whose value is
# the max-min spread across `battery_packs` rather than a single telemetry field.
_METRICS_24H = {
    "temp":           {"unit": "°C", "keep": "max"},
    "soc":            {"unit": "%",  "keep": "min"},
    "speed":          {"unit": "km/h", "keep": "max", "field": "speed"},
    "soc_spread":     {"unit": "%",  "keep": "max", "pack_field": "soc",
                       "detail_keys": ("min_soc", "max_soc", "socs")},
    "voltage_spread": {"unit": "V",  "keep": "max", "pack_field": "voltage",
                       "detail_keys": ("min_voltage", "max_voltage", "voltages")},
}


def _pack_values(telemetry, field):
    """Numeric `field` from every battery pack of one telemetry payload."""
    packs = telemetry.get("battery_packs") or {}
    vals = []
    for p in packs.values():
        if not isinstance(p, dict) or p.get(field) is None:
            continue
        try:
            vals.append(round(float(p[field]), 1))
        except (ValueError, TypeError):
            continue
    return vals


def _threshold_severity(val, threshold, critical_at=None):
    """Warning at the rule threshold, critical at `critical_at` (default 2x)."""
    if val is None or not threshold:
        return "normal"
    if val >= (critical_at if critical_at is not None else threshold * 2):
        return "critical"
    if val >= threshold:
        return "warning"
    return "normal"


def _livealerts_24h_uncached(spv, vendor, rule, metric, threshold=None, critical_at=None):
    """
    Aggregate the last-24h livealerts feed for one rule into one row per vehicle,
    keeping a time-ordered event timeline per vehicle (for the row dropdown).

    metric: "temp" / "speed" (keep max), "soc" (keep min), "soc_spread" /
    "voltage_spread" (keep the worst pack spread, plus its pack breakdown).
    """
    cfg = _METRICS_24H[metric]
    pack_field = cfg.get("pack_field")

    params = {"vendor": vendor, "spv": spv, "rule": rule}
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}
    resp = requests.get(LIVE_ALERTS_API_URL, params=params, headers=headers, timeout=UPSTREAM_TIMEOUT_SECONDS)
    resp.raise_for_status()
    raw_rows = resp.json().get("data", [])

    vehicles = {}
    for item in raw_rows:
        reg = item.get("registration_number")
        if not reg:
            continue
        inner = item.get("data") or {}
        telemetry = inner.get("data") or {}

        packs = []
        if pack_field:
            packs = _pack_values(telemetry, pack_field)
            val = round(max(packs) - min(packs), 1) if len(packs) >= 2 else None
        elif metric == "temp":
            val = telemetry.get("temperature")
            if val is None:
                pack_temps = _pack_values(telemetry, "cell_temperature_highest")
                val = max(pack_temps) if pack_temps else None
        else:
            val = telemetry.get(cfg.get("field", "soc"))
        try:
            val = round(float(val), 1) if val is not None else None
        except (ValueError, TypeError):
            val = None

        ts = _first_not_none(telemetry.get("timestamp"), item.get("triggered_at"), item.get("received_at"))
        try:
            ts = int(ts) if ts is not None else None
        except (ValueError, TypeError):
            ts = None

        entry = vehicles.setdefault(reg, {"count": 0, "value": None, "_first": None,
                                          "_last": None, "events": [], "packs": []})
        entry["count"] += 1
        if val is not None:
            worst = entry["value"] is None or (
                val > entry["value"] if cfg["keep"] == "max" else val < entry["value"])
            if worst:
                entry["value"] = val
                entry["packs"] = packs  # pack breakdown of the worst event
        if ts is not None:
            entry["_first"] = ts if entry["_first"] is None else min(entry["_first"], ts)
            entry["_last"] = ts if entry["_last"] is None else max(entry["_last"], ts)
        entry["events"].append({
            "_ts": ts,
            "time": _epoch_ms_to_ist_str(ts),
            "value": val,
            "message": inner.get("message") or (f"{val}{cfg['unit']}" if val is not None else ""),
        })

    result = []
    for reg, e in vehicles.items():
        e["events"].sort(key=lambda x: x["_ts"] if x["_ts"] is not None else 0)
        for ev in e["events"]:
            ev.pop("_ts", None)
        val = e["value"]
        if metric == "temp":
            severity = _temp_severity(val)
        elif metric == "soc":
            severity = _soc_severity(val)
        else:
            severity = _threshold_severity(val, threshold, critical_at)
        row = {
            "registration_number": reg,
            "value": val,
            "severity": severity,
            "count": e["count"],
            "first_time": _epoch_ms_to_ist_str(e["_first"]),
            "last_time": _epoch_ms_to_ist_str(e["_last"]),
            "events": e["events"],
        }
        if pack_field and e["packs"]:
            lo_key, hi_key, list_key = cfg["detail_keys"]
            row[lo_key] = min(e["packs"])
            row[hi_key] = max(e["packs"])
            row[list_key] = e["packs"]
        result.append(row)

    if cfg["keep"] == "max":
        result.sort(key=lambda r: r["value"] if r["value"] is not None else -1, reverse=True)
    else:
        result.sort(key=lambda r: r["value"] if r["value"] is not None else 999)

    snapshot = [{"registration_number": r["registration_number"], "value": r["value"]}
                for r in result if r["value"] is not None]
    return {"available": True, "vehicles": result, "snapshot": snapshot, "count": len(result)}


def _livealerts_24h(spv, vendor, rule, metric, threshold=None, critical_at=None):
    """Cached, parallel-safe front door for the 24-hour aggregation (see _livealerts_24h_uncached)."""
    # The key carries every input that changes the answer, not only the rule.
    key = f"lfa_24h_{spv}_{vendor}_{rule}_{metric}_{threshold}_{critical_at}"
    try:
        return swr_cache.cached_fetch(
            key,
            lambda: _livealerts_24h_uncached(spv, vendor, rule, metric, threshold, critical_at),
            fresh_ttl=SLOW_FRESH_SECONDS,
            stale_ttl=SLOW_STALE_SECONDS,
            max_stale=SLOW_MAX_STALE_SECONDS,
            lock_ttl=UPSTREAM_TIMEOUT_SECONDS + 10,
            wait=UPSTREAM_TIMEOUT_SECONDS + 5,
        )
    except swr_cache.UpstreamBusy:
        swr_cache.note_stale()  # tells the page to ask again shortly
        return _EMPTY_BLOCK()


def _fetch_dtc_alerts(spv, vendor, hours):
    """Cached front door for the DTC events (see _fetch_dtc_alerts_uncached)."""
    try:
        return swr_cache.cached_fetch(
            f"lfa_dtc_{spv}_{vendor}_{hours}",
            lambda: _fetch_dtc_alerts_uncached(spv, vendor, hours),
            fresh_ttl=SLOW_FRESH_SECONDS,
            stale_ttl=SLOW_STALE_SECONDS,
            # A 1-hour window must not drift: a 15-minute-old answer would cover 15 minutes outside it.
            max_stale=SLOW_MAX_STALE_SECONDS if hours >= 24 else DTC_LIVE_MAX_STALE_SECONDS,
            lock_ttl=DTC_LOCK_SECONDS,
            wait=DTC_WAIT_SECONDS,
        )
    except swr_cache.UpstreamBusy:
        swr_cache.note_stale()
        return _EMPTY_BLOCK()


def _EMPTY_BLOCK():
    """Answer while another request is still loading this block: nothing yet, the page asks again."""
    return {"available": False, "vehicles": [], "snapshot": [], "count": 0}


def _fetch_dtc_alerts_uncached(spv, vendor, hours):
    """
    Fleet-wide DTC events from the events API within the last `hours`, aggregated
    to one row per vehicle with a time-ordered event timeline (row dropdown).
    """
    now = datetime.now(IST)
    since = now - timedelta(hours=hours)
    start = since.date().strftime("%Y-%m-%d")
    end = now.date().strftime("%Y-%m-%d")

    rows, cursor = [], None
    deadline = time.monotonic() + DTC_TOTAL_DEADLINE_SECONDS
    for _ in range(20):  # pagination safety cap
        if time.monotonic() > deadline:
            # A partial list would look complete. Fail so the previous full answer keeps being shown.
            raise requests.exceptions.Timeout("events API too slow (deadline reached)")
        resp = fetch_alerts_page(vendor=vendor, spv=spv, start_date=start,
                                 end_date=end, page_size=1000, cursor=cursor,
                                 timeout=DTC_PAGE_TIMEOUT_SECONDS)
        if not resp.get("success"):
            raise requests.exceptions.RequestException(resp.get("error") or "events API error")
        rows.extend(resp.get("results", []) or [])
        if resp.get("has_next") and resp.get("next_cursor"):
            cursor = resp["next_cursor"]
        else:
            break

    vehicles = {}
    for a in rows:
        ts_dt = None
        ts_raw = a.get("event_timestamp")
        if ts_raw:
            try:
                ts_dt = datetime.fromisoformat(ts_raw)
                if ts_dt.tzinfo is None:
                    ts_dt = ts_dt.replace(tzinfo=timezone.utc)
                ts_dt = ts_dt.astimezone(IST)
            except (ValueError, TypeError):
                ts_dt = None
        if ts_dt is not None and ts_dt < since:
            continue
        reg = a.get("registration_number") or a.get("vehicle_number")
        if not reg:
            continue
        entry = vehicles.setdefault(reg, {"count": 0, "events": [], "_first": None, "_last": None})
        entry["count"] += 1
        entry["events"].append({
            "_ts": ts_dt,
            "time": ts_dt.strftime(_TS_FMT) if ts_dt else (ts_raw or ""),
            "code": a.get("dtc_code") or "",
            "message": a.get("description") or a.get("name") or "",
            "severity": (a.get("severity") or "").strip().title(),
            "system": a.get("system") or a.get("subsystem") or "",
        })
        if ts_dt is not None:
            entry["_first"] = ts_dt if entry["_first"] is None else min(entry["_first"], ts_dt)
            entry["_last"] = ts_dt if entry["_last"] is None else max(entry["_last"], ts_dt)

    result = []
    for reg, e in vehicles.items():
        e["events"].sort(key=lambda x: x["_ts"] or datetime.min.replace(tzinfo=IST))
        for ev in e["events"]:
            ev.pop("_ts", None)
        result.append({
            "registration_number": reg,
            "value": e["count"],
            "count": e["count"],
            "first_time": e["_first"].strftime(_TS_FMT) if e["_first"] else None,
            "last_time": e["_last"].strftime(_TS_FMT) if e["_last"] else None,
            "events": e["events"],
        })
    result.sort(key=lambda r: r["value"], reverse=True)
    snapshot = [{"registration_number": r["registration_number"], "value": r["value"]} for r in result]
    return {"available": True, "vehicles": result, "snapshot": snapshot, "count": len(result)}


def _safe(source_fn, label):
    """Run a category source; on failure log it and return an empty category."""
    try:
        return source_fn()
    except Exception as e:
        logger.warning("Live Fleet Alerts: %s source failed: %s", label, e)
        return _empty_category(available=True)


@login_required
def live_fleet_alerts(request):
    spv = request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")
    battery_url = re.sub(r"/live-fleet-alerts/.*$", "/battery/temp-vs-soc/", request.path)
    return render(request, "dashboard/live_fleet_alerts.html", {
        "spv": spv, "vendor": vendor, "battery_detail_url": battery_url,
    })


def _build_obd(mode, spv, vendor):
    """Temp / SOC / Speed / Imbalance / Voltage block (fast: one cached feed)."""
    if mode == "24h":
        # Every category has a 24h livealerts rule behind it. The five upstream calls are
        # independent, so they run side by side instead of one after another (worst case 15 s
        # instead of 75 s). Each runs in a copy of this request's context so a stale answer is
        # still reported to the request.
        jobs = {
            "temp": lambda: _safe(lambda: _livealerts_24h(spv, vendor, "OverTemperature", "temp"), "24h temp"),
            "soc": lambda: _safe(lambda: _livealerts_24h(spv, vendor, "SOCLow", "soc"), "24h soc"),
            "speed": lambda: _safe(lambda: _livealerts_24h(
                spv, vendor, "Overspeed", "speed",
                threshold=SPEED_THRESHOLD, critical_at=100), "24h speed"),
            "imbalance": lambda: _safe(lambda: _livealerts_24h(
                spv, vendor, "PackSOCImbalance", "soc_spread",
                threshold=SOC_IMBALANCE_THRESHOLD), "24h imbalance"),
            "voltage": lambda: _safe(lambda: _livealerts_24h(
                spv, vendor, "PackVoltageImbalance", "voltage_spread",
                threshold=PACK_VOLTAGE_IMBALANCE_THRESHOLD), "24h voltage"),
        }
        with ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="lfa24h") as pool:
            futures = {k: pool.submit(contextvars.copy_context().run, fn) for k, fn in jobs.items()}
            got = {k: f.result() for k, f in futures.items()}
        return {
            "temp": {**got["temp"], "threshold": 40},
            "soc": {**got["soc"], "threshold": 20},
            "speed": {**got["speed"], "threshold": SPEED_THRESHOLD},
            "imbalance": {**got["imbalance"], "threshold": SOC_IMBALANCE_THRESHOLD},
            "voltage": {**got["voltage"], "threshold": PACK_VOLTAGE_IMBALANCE_THRESHOLD},
        }
    def _temp():
        r = compute_live_alerts(
            spv, vendor, metric="temp", threshold=40, mode="high",
            value_fn=extract_max_temp, severity_fn=_temp_severity)
        return {"available": True, "vehicles": r["vehicles"], "snapshot": r["snapshot"],
                "count": r["total_vehicles"], "threshold": 40}

    def _soc():
        r = compute_live_alerts(
            spv, vendor, metric="soc", threshold=20, mode="low",
            value_fn=extract_min_soc, severity_fn=_soc_severity,
            snapshot_only_qualifying=True)
        return {"available": True, "vehicles": r["vehicles"], "snapshot": r["snapshot"],
                "count": r["total_vehicles"], "threshold": 20}

    extra_cache = {}

    def _extra():
        if "value" not in extra_cache:
            extra_cache["value"] = compute_fleet_extra_alerts(spv, vendor)
        return extra_cache["value"]

    def _extra_cat(key):
        e = _extra()[key]
        return {"available": True, "vehicles": e["vehicles"], "snapshot": e["vehicles"],
                "count": e["count"], "threshold": e["threshold"]}

    # Each category degrades independently: a failure in one (e.g. temp) still
    # lets the others render instead of blanking the whole Live tab.
    return {
        "temp": _safe(_temp, "live temp"),
        "soc": _safe(_soc, "live soc"),
        "speed": _safe(lambda: _extra_cat("overspeed"), "live speed"),
        "imbalance": _safe(lambda: _extra_cat("imbalance"), "live imbalance"),
        "voltage": _safe(lambda: _extra_cat("voltage"), "live voltage"),
    }


def _build_dtc(mode, spv, vendor):
    """DTC block (slower: paginated fleet-wide events API)."""
    hours = 24 if mode == "24h" else 1
    return {"dtc": _fetch_dtc_alerts(spv, vendor, hours)}


@login_required
@spv_override_allowed
def live_fleet_alerts_api(request):
    """
    Endpoint backing the page. `mode`=live|24h and `source`=obd|dtc|all.

    The frontend fetches obd and dtc *separately in parallel* so the fast cached
    OBD categories render immediately and the slower DTC events API doesn't block
    the page. Returns one uniform block per category:
    {available, vehicles, snapshot, count, threshold?}.
    """
    mode = request.GET.get("mode", "live").strip().lower()
    source = request.GET.get("source", "all").strip().lower()
    spv = request.GET.get("spv", "").strip() or request.session.get("selected_project", "ULTRATECH")
    vendor = SPV_VENDOR_MAP.get(spv, "intangles")
    stale = swr_cache.begin_tracking()  # gains an item whenever an older snapshot was served

    try:
        if source == "obd":
            payload = _build_obd(mode, spv, vendor)
        elif source == "dtc":
            payload = _build_dtc(mode, spv, vendor)
        else:
            payload = {**_build_obd(mode, spv, vendor), **_build_dtc(mode, spv, vendor)}
        # "stale": True tells the page this answer was the previous snapshot while a refresh runs,
        # so it asks again shortly to pick up the new data.
        return JsonResponse({"success": True, "mode": mode, "source": source, "stale": bool(stale),
                             "stale_age_seconds": int(max(stale)) if stale else 0, **payload})
    except Exception as e:
        logger.exception("Live Fleet Alerts API (%s) failed: %s", source, e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."})
    finally:
        swr_cache.end_tracking()
