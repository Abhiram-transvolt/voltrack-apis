"""
Live OBD alert service — backs the "Last 24 hrs" live cards on the High
Temperature and Low SOC pages.

Source: TWINS `latest_points_obd` feed (one latest telemetry point per vehicle).
We poll this feed (frontend refreshes every 5 min), pick the vehicles that cross
a threshold (temperature >= 40 °C, or SOC <= 20 %) and keep each qualifying event
in a server-side cache for one hour. So once a vehicle trips a high-temperature /
low-SOC event it stays on the chart for up to an hour even if its later readings
look fine — giving a rolling "last hour" view rather than a single instant.
"""

import time
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache

from dashboard.services import swr_cache

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

# How long per-vehicle reading history is retained in the cache. We no longer
# *show* the whole last hour — charts/tables reflect the current live reading —
# but we keep the history so we can (a) measure how long a vehicle has been in an
# alert state (duration) and (b) reject sensor noise by comparing each new
# reading against the recent trend.
EVENT_TTL_SECONDS = 3600  # 1 hour
# How long the raw upstream response counts as current. Older than this, the last snapshot
# is still served at once and refreshed in the background (see services/swr_cache.py), so a
# poll never waits on the slow upstream call.
RAW_TTL_SECONDS = 60
# The snapshot is kept this long: it is what a failed upstream call falls back to, so a
# transient TWINS timeout serves the last-known state instead of blanking the page.
LAST_GOOD_TTL_SECONDS = 1800  # 30 min
# Oldest snapshot that may still be shown as "live" while a refresh runs. Beyond this the
# request waits for fresh data instead.
MAX_STALE_SECONDS = 180  # 3 min: this is a live safety view, keep it close to real time

# ── Temporal (cache-based) noise filtering ───────────────────────────────────
# Static range filtering (see *_PLAUSIBLE_* below) catches absurd values, but a
# probe can still emit an in-range glitch — e.g. SOC reading 18 % for one poll
# when it was 70 % a minute earlier and 71 % the next. Battery temperature and
# SOC change gradually, so a jump larger than these bounds between two readings
# within NOISE_WINDOW_SECONDS is treated as a glitch and dropped (the last good
# cached value stands). This keeps a single noisy spike from plotting a bar or
# tripping a false alert.
NOISE_WINDOW_SECONDS = 1800  # only compare against readings this recent
_NOISE_MAX_JUMP = {
    "temp": 25.0,  # °C between consecutive readings
    "soc": 30.0,   # % between consecutive readings
}

# Candidate temperature fields across vendors (intangles uses temperature_highest;
# eka exposes only per-pack cell temperatures). We take the max of whatever exists.
_TEMP_FIELDS = (
    "temperature_highest",
    "cell_temperature_highest",  # gti / jm_baxi / eim
    "max_temperature",
    "a_cell_temperature_highest",
    "b_cell_temperature_highest",
    "c_cell_temperature_highest",
    "hves1_highest_cell_temperature",
    "hves2_highest_cell_temperature",
)

# Candidate SOC fields. intangles exposes a top-level `soc`; eka exposes per-pack
# SOC only. We take the lowest available pack SOC as the vehicle's SOC.
_SOC_FIELDS = (
    "soc",
    "a_battery_pack_soc",
    "b_battery_pack_soc",
    "c_battery_pack_soc",
)

# Per-pack SOC fields only (no top-level soc) — used to detect imbalance between
# packs on the same vehicle. A large spread points to a weak/failing pack.
_PACK_SOC_FIELDS = (
    "a_battery_pack_soc",
    "b_battery_pack_soc",
    "c_battery_pack_soc",
)

# Per-pack voltage fields — used to detect pack voltage imbalance (spread in volts
# between packs on the same vehicle).
_PACK_VOLTAGE_FIELDS = (
    "a_battery_pack_voltage",
    "b_battery_pack_voltage",
    "c_battery_pack_voltage",
)

# Live fleet-alert thresholds for the Live Fleet Alerts dashboard.
SPEED_THRESHOLD = 80.0               # km/h — over-speeding flag
SOC_IMBALANCE_THRESHOLD = 2.0        # % spread between packs — imbalance flag
PACK_VOLTAGE_IMBALANCE_THRESHOLD = 10.0  # V spread between packs — imbalance flag
SPEED_PLAUSIBLE_MAX = 150.0          # km/h — anything above is a sensor glitch
VOLTAGE_PLAUSIBLE_MIN = 0.0          # V
VOLTAGE_PLAUSIBLE_MAX = 2000.0       # V


# ── Sensor-noise filtering ──────────────────────────────────────────────────
# The raw OBD feed occasionally carries garbage from a faulty probe — a cell
# reading -40 °C, 1000 °C, a 250 % SOC, etc. We drop any value outside a
# physically plausible range before it can reach a chart or trip an alert, so
# the displayed numbers reflect real battery state rather than sensor glitches.
TEMP_PLAUSIBLE_MIN = -20.0   # °C
TEMP_PLAUSIBLE_MAX = 100.0   # °C
SOC_PLAUSIBLE_MIN = 0.0      # %
SOC_PLAUSIBLE_MAX = 100.0    # %


def _to_float(val):
    if val is None or val == "null" or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def extract_max_temp(reading):
    """Highest plausible temperature across every temperature field present."""
    temps = [
        t for t in (_to_float(reading.get(f)) for f in _TEMP_FIELDS)
        if t is not None and TEMP_PLAUSIBLE_MIN <= t <= TEMP_PLAUSIBLE_MAX
    ]
    return round(max(temps), 1) if temps else None


def extract_min_soc(reading):
    """Lowest plausible SOC across the top-level / per-pack SOC fields present."""
    socs = [
        s for s in (_to_float(reading.get(f)) for f in _SOC_FIELDS)
        if s is not None and SOC_PLAUSIBLE_MIN <= s <= SOC_PLAUSIBLE_MAX
    ]
    return round(min(socs), 1) if socs else None


def extract_speed(reading):
    """Plausible vehicle speed (km/h), or None."""
    sp = _to_float(reading.get("speed"))
    if sp is None or sp < 0 or sp > SPEED_PLAUSIBLE_MAX:
        return None
    return round(sp, 1)


def extract_pack_socs(reading):
    """Per-pack SOCs present on the reading (excludes the top-level `soc`)."""
    return [
        s for s in (_to_float(reading.get(f)) for f in _PACK_SOC_FIELDS)
        if s is not None and SOC_PLAUSIBLE_MIN <= s <= SOC_PLAUSIBLE_MAX
    ]


def extract_pack_voltages(reading):
    """Per-pack voltages present on the reading."""
    return [
        v for v in (_to_float(reading.get(f)) for f in _PACK_VOLTAGE_FIELDS)
        if v is not None and VOLTAGE_PLAUSIBLE_MIN <= v <= VOLTAGE_PLAUSIBLE_MAX
    ]


def _reading_epoch(reading):
    """Best-effort reading timestamp (epoch seconds)."""
    gps = reading.get("gps_time")
    try:
        if gps is not None:
            return int(gps)
    except (ValueError, TypeError):
        pass
    dt_str = reading.get("event_datetime")
    if dt_str:
        try:
            return int(datetime.strptime(str(dt_str), "%Y-%m-%d %H:%M:%S")
                       .replace(tzinfo=IST).timestamp())
        except (ValueError, TypeError):
            pass
    return None


def _epoch_to_ist_str(ts):
    try:
        return datetime.fromtimestamp(int(ts), IST).strftime("%d %b %Y, %I:%M %p")
    except (ValueError, TypeError, OSError):
        return None


def _format_span(first_ts, last_ts):
    try:
        secs = max(0, int(last_ts) - int(first_ts))
        if secs < 60:
            return f"{secs}s"
        mins = secs // 60
        if mins < 60:
            return f"{mins}m"
        hours, rem = divmod(mins, 60)
        return f"{hours}h {rem}m" if rem else f"{hours}h"
    except (ValueError, TypeError):
        return "-"


def _fetch_latest_points_obd_upstream(vendor, spv, timeout):
    """One call to the TWINS latest_points_obd feed -> {reg: latest reading}. May raise."""
    base = getattr(settings, "TWINS_API_URL", None)
    token = getattr(settings, "TWINS_API_TOKEN", None)
    if not base:
        raise requests.exceptions.RequestException("TWINS_API_URL not configured")

    url = f"{base.rstrip('/')}/latest_points_obd"
    headers = {"Authorization": f"Bearer {token}"} if token else None
    resp = requests.get(url, params={"vendor": vendor, "spv": spv}, headers=headers, timeout=timeout)
    resp.raise_for_status()
    vehicles_raw = resp.json().get("vehicles", {}) or {}

    flattened = {}
    for reg, points in vehicles_raw.items():
        if isinstance(points, list):
            reading = points[0] if points else None
        elif isinstance(points, dict):
            reading = points
        else:
            reading = None
        if reading:
            flattened[reg] = reading
    return flattened


def fetch_latest_points_obd(vendor, spv, timeout=None):
    """
    Fetch the TWINS latest_points_obd feed, returning {reg: reading} (latest point
    per vehicle).

    The upstream call is slow (seconds, up to ``timeout``), so it goes through
    ``swr_cache.cached_fetch``: a snapshot younger than RAW_TTL_SECONDS is returned as is;
    an older one (up to MAX_STALE_SECONDS) is returned at once while ONE background refresh
    updates it; with nothing usable cached, one request fetches and the others wait for it.
    On an upstream failure the last snapshot (kept LAST_GOOD_TTL_SECONDS) is served, and only
    when there is none does the error propagate.
    """
    if timeout is None:
        timeout = getattr(settings, "TWINS_OBD_TIMEOUT", 20)
    return swr_cache.cached_fetch(
        f"live_obd_snapshot_{vendor}_{spv}",
        lambda: _fetch_latest_points_obd_upstream(vendor, spv, timeout),
        fresh_ttl=RAW_TTL_SECONDS,
        stale_ttl=LAST_GOOD_TTL_SECONDS,
        max_stale=MAX_STALE_SECONDS,
        lock_ttl=timeout + 10,
        wait=timeout + 5,
    )


def _latest_cached_reading(history):
    """Most recent (ts, value) from a vehicle's cached history, or (None, None)."""
    best_ts, best_val = None, None
    for ts_str, ev in history.items():
        try:
            ts = int(ts_str)
        except (ValueError, TypeError):
            continue
        v = ev.get("value")
        if v is None:
            continue
        if best_ts is None or ts > best_ts:
            best_ts, best_val = ts, v
    return best_ts, best_val


def _is_noise(value, ts, history, metric):
    """
    True when `value` is an implausible jump from the last good cached reading
    for this vehicle (and therefore should be dropped as sensor noise).
    """
    prev_ts, prev_val = _latest_cached_reading(history)
    if prev_ts is None or prev_val is None:
        return False
    if abs(ts - prev_ts) > NOISE_WINDOW_SECONDS:
        return False  # too stale to compare against
    return abs(value - prev_val) >= _NOISE_MAX_JUMP.get(metric, float("inf"))


def compute_live_alerts(spv, vendor, *, metric, threshold, mode, value_fn,
                        severity_fn, snapshot_only_qualifying=False):
    """
    Build the live alert payload for one metric.

    metric    : "temp" | "soc" (used for cache namespacing + message text)
    threshold : qualifying boundary
    mode      : "high" (value >= threshold) | "low" (value <= threshold)
    value_fn  : reading -> numeric value (extract_max_temp / extract_min_soc)
    severity_fn: value -> "critical" | "warning" | "normal"
    snapshot_only_qualifying: when True the chart snapshot is limited to vehicles
        currently crossing the threshold (used for SOC so the graph never plots
        a vehicle above 20 %); when False the snapshot is every live vehicle.

    What is *shown* (snapshot + vehicles) reflects the current live readings, not
    the last hour. The cached per-vehicle history is used only to (a) reject
    noisy readings and (b) compute how long each alerting vehicle has been in the
    alert state.
    """
    readings = fetch_latest_points_obd(vendor, spv)
    now = int(time.time())
    cutoff = now - EVENT_TTL_SECONDS

    state_key = f"live_obd_state_{metric}_{spv}_{vendor}"
    state = cache.get(state_key) or {}  # {reg: {ts_str: {value, time, message, alerting}}}

    # Pass 1 — fold each current reading into the history, dropping sensor noise.
    # We keep ALL clean readings (not just alerting ones) so the noise filter has
    # a trend to compare against and durations can span recovered dips.
    live = {}  # reg -> {"value": v, "ts": ts}  current, noise-filtered reading
    for reg, reading in readings.items():
        val = value_fn(reading)
        if val is None:
            continue
        ts = _reading_epoch(reading) or now
        if ts < cutoff:
            continue
        if _is_noise(val, ts, state.get(reg, {}), metric):
            continue
        live[reg] = {"value": val, "ts": ts}
        qualifies = val >= threshold if mode == "high" else val <= threshold
        unit = "°C" if metric == "temp" else "%"
        msg = ("Over-temperature" if metric == "temp" else "Low SOC") + f": {val}{unit}"
        bucket = state.setdefault(reg, {})
        bucket[str(ts)] = {"value": val, "time": _epoch_to_ist_str(ts),
                           "message": msg, "alerting": qualifies}

    # Prune history to the retention window; drop vehicles with nothing left.
    pruned = {}
    for reg, events in state.items():
        kept = {k: v for k, v in events.items() if int(k) >= cutoff}
        if kept:
            pruned[reg] = kept
    cache.set(state_key, pruned, EVENT_TTL_SECONDS)

    # Result = vehicles whose CURRENT reading crosses the threshold (live alerts
    # only). Duration comes from the cache: the trailing run of consecutive
    # alerting readings ending at the current one.
    result = []
    for reg, cur in live.items():
        val = cur["value"]
        qualifies = val >= threshold if mode == "high" else val <= threshold
        if not qualifies:
            continue
        items = sorted(pruned.get(reg, {}).items(), key=lambda kv: int(kv[0]))
        streak = []
        for k, e in reversed(items):
            if e.get("alerting"):
                streak.append((int(k), e))
            else:
                break
        streak.reverse()
        if streak:
            first_ts = streak[0][0]
            streak_vals = [e["value"] for _, e in streak if e["value"] is not None]
        else:  # current reading not yet in cache (e.g. epoch unavailable)
            first_ts = cur["ts"]
            streak_vals = [val]
        last_ts = cur["ts"]
        peak = (max(streak_vals) if mode == "high" else min(streak_vals)) if streak_vals else val
        result.append({
            "registration_number": reg,
            "spv": spv,
            "count": len(streak) or 1,
            "value": peak,
            "current_value": val,
            "severity": severity_fn(peak),
            "first_time": _epoch_to_ist_str(first_ts),
            "last_time": _epoch_to_ist_str(last_ts),
            "duration": _format_span(first_ts, last_ts),
            # Raw values so the client can sort columns reliably.
            "first_ts": first_ts,
            "last_ts": last_ts,
            "duration_secs": max(0, last_ts - first_ts),
            "events": [{"time": e["time"], "value": e["value"], "message": e["message"]}
                       for _, e in streak],
        })

    if mode == "high":
        result.sort(key=lambda r: r["value"] if r["value"] is not None else -1, reverse=True)
        fleet_value = max((r["value"] for r in result if r["value"] is not None), default=None)
    else:
        result.sort(key=lambda r: r["value"] if r["value"] is not None else 999)
        fleet_value = min((r["value"] for r in result if r["value"] is not None), default=None)

    # Live snapshot for the chart — current (noise-filtered) readings only. For
    # SOC we exclude anything above the threshold so the graph never plots a
    # healthy vehicle; for temperature we plot the whole live fleet.
    snapshot = []
    for reg, cur in live.items():
        v = cur["value"]
        if snapshot_only_qualifying:
            if not (v >= threshold if mode == "high" else v <= threshold):
                continue
        snapshot.append({"registration_number": reg, "value": v})
    snapshot.sort(key=lambda r: r["value"], reverse=(mode == "high"))

    return {
        "success": True,
        "metric": metric,
        "vehicles": result,
        "snapshot": snapshot,
        "snapshot_count": len(snapshot),
        "critical_count": sum(1 for r in result if r["severity"] == "critical"),
        "fleet_value": fleet_value,
        "total_vehicles": len(result),
        "total_events": sum(r["count"] for r in result),
    }


def compute_fleet_extra_alerts(spv, vendor, *, speed_threshold=SPEED_THRESHOLD,
                               imbalance_threshold=SOC_IMBALANCE_THRESHOLD,
                               voltage_threshold=PACK_VOLTAGE_IMBALANCE_THRESHOLD):
    """
    Instantaneous over-speeding, SOC-imbalance and pack-voltage-imbalance alerts
    for the Live Fleet Alerts dashboard.

    Reuses the same cached `latest_points_obd` feed as compute_live_alerts, so
    hitting this alongside the temp/SOC charts costs at most one upstream call.
    Unlike temp/SOC these are point-in-time snapshots (not persisted for an hour)
    — they reflect the fleet's current state. Each record carries a standard
    `value`/`first_time`/`last_time` shape (matching compute_live_alerts) plus
    metric-specific detail fields, so the frontend can render them uniformly.
    """
    readings = fetch_latest_points_obd(vendor, spv)
    now = int(time.time())

    overspeed, imbalance, voltage = [], [], []
    for reg, reading in readings.items():
        ts = _reading_epoch(reading) or now
        t = _epoch_to_ist_str(ts)

        sp = extract_speed(reading)
        if sp is not None and sp >= speed_threshold:
            overspeed.append({
                "registration_number": reg, "value": sp, "speed": sp,
                "first_time": t, "last_time": t, "time": t,
            })

        packs = extract_pack_socs(reading)
        if len(packs) >= 2:
            spread = round(max(packs) - min(packs), 1)
            if spread >= imbalance_threshold:
                imbalance.append({
                    "registration_number": reg, "value": spread, "spread": spread,
                    "min_soc": round(min(packs), 1), "max_soc": round(max(packs), 1),
                    "socs": [round(s, 1) for s in packs],
                    "first_time": t, "last_time": t, "time": t,
                })

        pvs = extract_pack_voltages(reading)
        if len(pvs) >= 2:
            vspread = round(max(pvs) - min(pvs), 1)
            if vspread >= voltage_threshold:
                voltage.append({
                    "registration_number": reg, "value": vspread, "spread": vspread,
                    "min_voltage": round(min(pvs), 1), "max_voltage": round(max(pvs), 1),
                    "voltages": [round(v, 1) for v in pvs],
                    "first_time": t, "last_time": t, "time": t,
                })

    overspeed.sort(key=lambda r: r["value"], reverse=True)
    imbalance.sort(key=lambda r: r["value"], reverse=True)
    voltage.sort(key=lambda r: r["value"], reverse=True)

    return {
        "overspeed": {"count": len(overspeed), "threshold": speed_threshold, "vehicles": overspeed},
        "imbalance": {"count": len(imbalance), "threshold": imbalance_threshold, "vehicles": imbalance},
        "voltage": {"count": len(voltage), "threshold": voltage_threshold, "vehicles": voltage},
    }
