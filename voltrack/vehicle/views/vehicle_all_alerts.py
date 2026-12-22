from dashboard.spv_registry import derived
import json
import os
import requests
from collections import defaultdict
from datetime import date, timedelta
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from dashboard.vendor_spv_list import VENDOR_SPV_LIST

VOLTRACK_API_BASE_URL = os.getenv("VOLTRACK_API_BASE_URL")
VOLTRACK_API_TOKEN = os.getenv("VOLTRACK_API_TOKEN")

ALL_SPVS = derived(lambda: sorted(VENDOR_SPV_LIST.keys()))


def _get_headers():
    return {
        "x-api-key": VOLTRACK_API_TOKEN,
        "Content-Type": "application/json",
    }


def _date_params(selected_date: str) -> dict:
    return {"start_date": selected_date, "end_date": selected_date}


def fetch_high_temp_alerts(selected_date: str):
    try:
        url = f"{VOLTRACK_API_BASE_URL}/analytics/high-temperature"
        response = requests.get(
            url, headers=_get_headers(), params=_date_params(selected_date), timeout=15
        )
        response.raise_for_status()
        results = response.json().get("data", [])
        filtered = [
            r for r in results
            if r.get("max_temperature") is not None
            and float(r["max_temperature"]) >= 40.0
        ]
        return {"success": True, "results": filtered}
    except Exception as e:
        return {"success": False, "error": str(e), "results": []}


def fetch_low_soc_alerts(selected_date: str):
    try:
        url = f"{VOLTRACK_API_BASE_URL}/analytics/low-soc-sessions"
        response = requests.get(
            url, headers=_get_headers(), params=_date_params(selected_date), timeout=15
        )
        response.raise_for_status()
        return {"success": True, "results": response.json().get("data", [])}
    except Exception as e:
        return {"success": False, "error": str(e), "results": []}


def fetch_soc_jump_drop_alerts(selected_date: str):
    try:
        url = f"{VOLTRACK_API_BASE_URL}/analytics/soc-jump-drop"
        response = requests.get(
            url, headers=_get_headers(), params=_date_params(selected_date), timeout=15
        )
        response.raise_for_status()
        return {"success": True, "results": response.json().get("data", [])}
    except Exception as e:
        return {"success": False, "error": str(e), "results": []}


def _spv_counts_full(results: list) -> list:
    """Return list of (spv, count) for ALL known SPVs — 0 if no occurrences."""
    counts = {spv: 0 for spv in ALL_SPVS}
    for r in results:
        spv = r.get("spv", "Unknown")
        counts[spv] = counts.get(spv, 0) + 1
    return sorted(counts.items())


def _bubble_data(results: list) -> str:
    """Build bubble chart data for SOC jump/drop."""
    groups = defaultdict(lambda: defaultdict(list))
    for r in results:
        spv = r.get("spv", "Unknown")
        vehicle = r.get("registration_number", "Unknown")
        mag = abs(float(r.get("soc_change", 0) or 0))
        groups[spv][vehicle].append(mag)

    vehicles = []
    for spv in sorted(groups.keys()):
        for vehicle in sorted(groups[spv].keys()):
            vehicles.append((spv, vehicle))
    vehicle_index = {v: i for i, (_, v) in enumerate(vehicles)}

    bubbles = []
    for spv, vehicle in vehicles:
        mags = groups[spv][vehicle]
        freq = len(mags)
        radius = min(5 + freq * 2, 25)
        for mag in mags:
            bubbles.append({
                "x": vehicle_index[vehicle],
                "y": round(mag, 2),
                "r": radius,
                "vehicle": vehicle,
                "spv": spv,
                "freq": freq,
            })
    labels = [v for _, v in vehicles]
    return json.dumps({"labels": labels, "bubbles": bubbles})


def fetch_ht_vehicles_per_spv(start_date: str, end_date: str):
    try:
        url = f"{VOLTRACK_API_BASE_URL}/analytics/high-temperature/vehicles-per-spv"
        response = requests.get(
            url, headers=_get_headers(),
            params={"start_date": start_date, "end_date": end_date},
            timeout=20,
        )
        response.raise_for_status()
        body = response.json()
        return {
            "success": True,
            "data": body.get("data", {}),
            "spv_totals": body.get("spv_totals", {}),
        }
    except Exception as e:
        return {"success": False, "error": str(e), "data": {}, "spv_totals": {}}


def _vehicle_chart_data(results: list, value_key: str, agg="max") -> str:
    """Build a flat JSON list of {vehicle, spv, value} for a single combined chart."""
    vehicle_data = defaultdict(lambda: {"spv": "Unknown", "values": []})
    for r in results:
        vehicle = r.get("registration_number", "Unknown")
        val = r.get(value_key)
        if val is not None:
            vehicle_data[vehicle]["spv"] = r.get("spv", "Unknown")
            vehicle_data[vehicle]["values"].append(float(val))

    rows = []
    for vehicle in sorted(vehicle_data.keys()):
        info = vehicle_data[vehicle]
        vals = info["values"]
        if not vals:
            continue
        pick = max(vals) if agg == "max" else min(vals)
        rows.append({
            "vehicle": vehicle,
            "spv": info["spv"],
            "value": round(pick, 1),
        })
    return json.dumps(rows)


@login_required
def vehicle_all_alerts(request):
    alert_type = request.GET.get("alert_type", "high_temp")

    yesterday = (date.today() - timedelta(days=1)).strftime("%Y-%m-%d")
    selected_date = request.GET.get("selected_date", yesterday)

    high_temp_data     = {"success": False, "results": []}
    low_soc_data       = {"success": False, "results": []}
    soc_jump_drop_data = {"success": False, "results": []}

    ht_30day_data = {"success": False, "data": {}, "spv_totals": {}}

    today_str     = date.today().strftime("%Y-%m-%d")
    default_start = (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
    ht_30day_start = request.GET.get("ht_30day_start", default_start)
    ht_30day_end   = request.GET.get("ht_30day_end", today_str)

    if alert_type == "high_temp":
        high_temp_data = fetch_high_temp_alerts(selected_date)
        ht_30day_data  = fetch_ht_vehicles_per_spv(ht_30day_start, ht_30day_end)
    elif alert_type == "low_soc":
        low_soc_data = fetch_low_soc_alerts(selected_date)
    elif alert_type == "soc_jump_drop":
        soc_jump_drop_data = fetch_soc_jump_drop_alerts(selected_date)

    # SPV-wise counts — all known SPVs always present
    ht_spv_counts  = _spv_counts_full(high_temp_data["results"])
    soc_spv_counts = _spv_counts_full(low_soc_data["results"])
    jd_spv_counts  = _spv_counts_full(soc_jump_drop_data["results"])

    soc_jump_count = sum(
        1 for r in soc_jump_drop_data["results"] if r.get("event_type") == "jump"
    )
    soc_drop_count = sum(
        1 for r in soc_jump_drop_data["results"] if r.get("event_type") == "drop"
    )

    bubble_data = _bubble_data(soc_jump_drop_data["results"])

    ht_chart_data = _vehicle_chart_data(
        high_temp_data["results"], "max_temperature", agg="max"
    )
    soc_chart_data = _vehicle_chart_data(
        low_soc_data["results"], "min_soc", agg="min"
    )

    # ── JSON-safe versions for frequency charts ──────────────────────────────
    # Django renders list-of-tuples as [('SPV', 3), ...] which is invalid JS.
    # Pass as json.dumps so the template receives clean [[...], ...] arrays.
    ht_spv_counts_json  = json.dumps([[s, c] for s, c in ht_spv_counts])
    soc_spv_counts_json = json.dumps([[s, c] for s, c in soc_spv_counts])
    jd_spv_counts_json  = json.dumps([[s, c] for s, c in jd_spv_counts])

    # ── 30-day high-temp summary JSON for JS charts ───────────────────────────
    ht_30day_spv_totals_json = json.dumps(ht_30day_data.get("spv_totals", {}))
    # All vehicles per SPV sorted by event count descending (fully shown when expanded)
    ht_30day_per_spv_json = json.dumps({
        spv: sorted(vehicles, key=lambda v: v["high_temp_event_count"], reverse=True)
        for spv, vehicles in ht_30day_data.get("data", {}).items()
    })

    context = {
        "alert_type": alert_type,
        "selected_date": selected_date,
        "high_temp_data": high_temp_data,
        "low_soc_data": low_soc_data,
        "soc_jump_drop_data": soc_jump_drop_data,
        "ht_spv_counts":  ht_spv_counts,
        "soc_spv_counts": soc_spv_counts,
        "jd_spv_counts":  jd_spv_counts,
        # JSON-serialised versions for JS frequency charts
        "ht_spv_counts_json":  ht_spv_counts_json,
        "soc_spv_counts_json": soc_spv_counts_json,
        "jd_spv_counts_json":  jd_spv_counts_json,
        "soc_jump_count": soc_jump_count,
        "soc_drop_count": soc_drop_count,
        "bubble_data": bubble_data,
        "all_spvs": ALL_SPVS,
        "ht_chart_data": ht_chart_data,
        "soc_chart_data": soc_chart_data,
        # 30-day summary
        "ht_30day_spv_totals_json": ht_30day_spv_totals_json,
        "ht_30day_per_spv_json": ht_30day_per_spv_json,
        "ht_30day_success": ht_30day_data["success"],
        "ht_30day_start": ht_30day_start,
        "ht_30day_end": ht_30day_end,
    }

    return render(request, "vehicle/all_alerts.html", context)