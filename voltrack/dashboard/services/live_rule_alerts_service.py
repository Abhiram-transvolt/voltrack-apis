"""
Last-24h rule alerts from the Voltrack `analytics/livealerts` feed.

Shared by the Pack SoC Imbalance, Pack Voltage Imbalance and Speed Violation
dashboards, which each render an identical "live alerts" card on top of their
historical report. The feed emits one record per trigger (repeated while the
condition persists), so records are collapsed to one row per vehicle holding the
worst value, an alert count and a time-ordered timeline of every event.

Payload shape matches reports.views.low_soc_report.low_soc_live_api so every
card shares one frontend contract (see
dashboard/templates/dashboard/partials/live_alerts_card.html).
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
LIVE_ALERTS_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/livealerts"
_TS_FMT = "%d %b %Y, %I:%M %p"

# One entry per supported metric. `pack_field` marks the imbalance metrics,
# whose value is the max-min spread across `battery_packs`; the others read a
# single telemetry `field`. All three keep the worst (highest) value per vehicle.
METRICS = {
    "soc_imbalance": {
        "rule": "PackSOCImbalance",
        "pack_field": "soc",
        "threshold": 2.0,
        "critical_at": 4.0,
        "unit": "%",
    },
    "voltage_imbalance": {
        "rule": "PackVoltageImbalance",
        "pack_field": "voltage",
        "threshold": 10.0,
        "critical_at": 20.0,
        "unit": "V",
    },
    "overspeed": {
        "rule": "Overspeed",
        "field": "speed",
        "threshold": 80.0,
        "critical_at": 100.0,
        "unit": "km/h",
    },
}


def _epoch_ms_to_ist_str(ts):
    try:
        if ts is None:
            return None
        return datetime.fromtimestamp(int(ts) / 1000, IST).strftime(_TS_FMT)
    except (ValueError, TypeError, OSError):
        return None


def _format_span(first_ms, last_ms):
    """Human span between the first and last alert of a vehicle."""
    if first_ms is None or last_ms is None:
        return "-"
    try:
        mins = max(0, int((int(last_ms) - int(first_ms)) / 60000))
        if mins < 60:
            return f"{mins}m"
        hours, rem = divmod(mins, 60)
        return f"{hours}h {rem}m" if rem else f"{hours}h"
    except (ValueError, TypeError):
        return "-"


def _pack_values(telemetry, field):
    """Numeric `field` from every battery pack of one telemetry payload."""
    packs = telemetry.get("battery_packs") or {}
    out = []
    for name, p in sorted(packs.items()):
        if not isinstance(p, dict) or p.get(field) is None:
            continue
        try:
            out.append({"pack": str(name).upper(), "value": round(float(p[field]), 1)})
        except (ValueError, TypeError):
            continue
    return out


def _location(telemetry):
    """{lat, lon} when the reading is geotagged (over-speed alerts carry GPS)."""
    lat, lon = telemetry.get("gps_lat"), telemetry.get("gps_lon")
    if lat is None or lon is None:
        return None
    try:
        return {"lat": round(float(lat), 6), "lon": round(float(lon), 6)}
    except (ValueError, TypeError):
        return None


def _severity(value, cfg):
    if value is None:
        return "normal"
    if value >= cfg["critical_at"]:
        return "critical"
    if value >= cfg["threshold"]:
        return "warning"
    return "normal"


def fetch_live_rule_alerts(spv, vendor, metric):
    """
    One row per vehicle for the last 24h of `metric` alerts (a key of METRICS).
    Raises requests.RequestException if the feed is unavailable.
    """
    cfg = METRICS[metric]
    pack_field = cfg.get("pack_field")

    params = {"vendor": vendor, "spv": spv, "rule": cfg["rule"]}
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}
    resp = requests.get(LIVE_ALERTS_API_URL, params=params, headers=headers, timeout=15)
    resp.raise_for_status()
    raw_rows = resp.json().get("data", []) or []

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
            vals = [p["value"] for p in packs]
            value = round(max(vals) - min(vals), 1) if len(vals) >= 2 else None
        else:
            value = telemetry.get(cfg["field"])
            try:
                value = round(float(value), 1) if value is not None else None
            except (ValueError, TypeError):
                value = None

        ts = telemetry.get("timestamp") or item.get("triggered_at") or item.get("received_at")
        try:
            ts = int(ts) if ts is not None else None
        except (ValueError, TypeError):
            ts = None

        entry = vehicles.setdefault(reg, {
            "registration_number": reg,
            "spv": item.get("spv") or spv,
            "count": 0,
            "value": None,
            "packs": [],
            "_first_ms": None,
            "_last_ms": None,
            "events": [],
        })
        entry["count"] += 1
        if value is not None and (entry["value"] is None or value > entry["value"]):
            entry["value"] = value
            entry["packs"] = packs  # pack breakdown of the worst event
        if ts is not None:
            entry["_first_ms"] = ts if entry["_first_ms"] is None else min(entry["_first_ms"], ts)
            entry["_last_ms"] = ts if entry["_last_ms"] is None else max(entry["_last_ms"], ts)
        entry["events"].append({
            "ts": ts,
            "time": _epoch_ms_to_ist_str(ts),
            "value": value,
            "packs": packs,
            "location": _location(telemetry),
            "message": inner.get("message") or "",
        })

    result = []
    for entry in vehicles.values():
        entry["events"].sort(key=lambda e: e["ts"] if e["ts"] is not None else 0)
        val = entry["value"]
        pack_vals = [p["value"] for p in entry["packs"]]
        result.append({
            "registration_number": entry["registration_number"],
            "spv": entry["spv"],
            "count": entry["count"],
            "value": val,
            "severity": _severity(val, cfg),
            "packs": entry["packs"],
            "min_value": min(pack_vals) if pack_vals else None,
            "max_value": max(pack_vals) if pack_vals else None,
            "first_time": _epoch_ms_to_ist_str(entry["_first_ms"]),
            "last_time": _epoch_ms_to_ist_str(entry["_last_ms"]),
            "duration": _format_span(entry["_first_ms"], entry["_last_ms"]),
            "first_ts": entry["_first_ms"],
            "last_ts": entry["_last_ms"],
            "duration_secs": (max(0, int((entry["_last_ms"] - entry["_first_ms"]) / 1000))
                              if entry["_first_ms"] is not None and entry["_last_ms"] is not None else None),
            "events": [{"time": e["time"], "value": e["value"], "packs": e["packs"],
                        "location": e["location"], "message": e["message"]} for e in entry["events"]],
        })

    # Worst value first (most severe at top).
    result.sort(key=lambda r: r["value"] if r["value"] is not None else -1, reverse=True)

    values = [r["value"] for r in result if r["value"] is not None]
    return {
        "success": True,
        "metric": metric,
        "unit": cfg["unit"],
        "threshold": cfg["threshold"],
        "critical_at": cfg["critical_at"],
        "vehicles": result,
        "critical_count": sum(1 for r in result if r["severity"] == "critical"),
        "fleet_value": max(values) if values else None,
        "total_vehicles": len(result),
        "total_events": sum(r["count"] for r in result),
    }
