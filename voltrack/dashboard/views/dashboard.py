import requests
import logging
import psycopg2
from collections import defaultdict
from datetime import date
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings

from ..vendor_spv_list import VENDOR_SPV_LIST

logger = logging.getLogger(__name__)


# ============================================================================
# ENERGY EFFICIENCY FETCH
# ============================================================================

def _fetch_energy_efficiency_data(vendor: str, spv: str) -> list:

    url = f"{settings.PROCESSED_API_BASE_URL}/energy-efficiency"

    params = {
        "vendor": vendor,
        "spv": spv,
    }

    headers = {}
    if settings.PROCESSED_API_TOKEN:
        headers["x-api-key"] = settings.PROCESSED_API_TOKEN

    try:
        response = requests.get(url, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        return response.json().get("data", [])

    except requests.exceptions.HTTPError as e:
        logger.error(
            f"[dashboard] Efficiency API HTTP {e.response.status_code} "
            f"| Response: {e.response.text}"
        )
        return []


# ============================================================================
# VEHICLE MASTER - TOTAL COUNT
# ============================================================================

def _fetch_total_vehicle_count() -> int:
    try:
        conn = psycopg2.connect(settings.VEHICLE_DATABASE_URL)
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT COUNT(DISTINCT "registration_number")
            FROM "{settings.VEHICLE_MASTER_TABLE}"
            WHERE "registration_number" IS NOT NULL
              AND "registration_number" != ''
        """)
        count = cursor.fetchone()[0]
        cursor.close()
        conn.close()
        return count
    except Exception as e:
        logger.error(f"[dashboard] Vehicle master count fetch failed: {e}")
        return 0


# ============================================================================
# DASHBOARD VIEW
# ============================================================================

@login_required
def dashboard(request):

    # # ---------------- BMS CONFIG ----------------
    # api_base = settings.VOLTRACK_API_BASE_URL
    # bms_url = f"{api_base}/raw-db/bms-raw-parsed"
    # bms_headers = {"x-api-key": settings.VOLTRACK_API_TOKEN}

    # # ---------------- Collect Vendor-SPV Pairs ----------------
    # all_vendor_spv_pairs = set()
    # for spv_name, vendor_list in VENDOR_SPV_LIST.items():
    #     for vendor in vendor_list:
    #         all_vendor_spv_pairs.add((vendor.lower(), spv_name.upper()))

    # # ---------------- BMS Aggregation ----------------
    # spv_stats = defaultdict(lambda: {
    #     "vehicles": set(),
    #     "soh_total": 0,
    #     "soh_count": 0,
    #     "soc_total": 0,
    #     "soc_count": 0,
    #     "max_temp": 0,
    # })

    # try:
    #     all_vendors = set(v for v, _ in all_vendor_spv_pairs)

    #     for vendor in all_vendors:

    #         seen_vehicles = set()

    #         for page in range(1, 11):  # pages 1 to 10

    #             params = {"vendor": vendor, "page_size": 1000, "page": page}

    #             response = requests.get(
    #                 bms_url,
    #                 headers=bms_headers,
    #                 params=params,
    #                 timeout=30
    #             )
    #             response.raise_for_status()

    #             response_json = response.json()
    #             data = response_json.get("data", [])

    #             for r in data:

    #                 vendor_name = r.get("vendor", "").lower()
    #                 spv_name = r.get("spv", "").upper()

    #                 if not spv_name:
    #                     continue

    #                 reg = r.get("registration_number")
    #                 if not reg or reg in seen_vehicles:
    #                     continue
    #                 seen_vehicles.add(reg)

    #                 key = f"{vendor_name.upper()} - {spv_name}"

    #                 spv_stats[key]["vehicles"].add(reg)

    #                 # -------- Normalize Vendor Format --------
    #                 final_soh = None
    #                 final_soc = None
    #                 final_temp = None

    #                 if vendor_name == "intangles":
    #                     final_soh = r.get("soh")
    #                     final_soc = r.get("soc")
    #                     final_temp = r.get("temperature_highest")

    #                 elif vendor_name == "eka":
    #                     soh_vals = [
    #                         r.get("soh_a_battery"),
    #                         r.get("soh_b_battery"),
    #                         r.get("soh_c_battery"),
    #                     ]
    #                     soc_vals = [
    #                         r.get("a_battery_pack_soc"),
    #                         r.get("b_battery_pack_soc"),
    #                         r.get("c_battery_pack_soc"),
    #                     ]
    #                     temp_vals = [
    #                         r.get("a_cell_temperature_highest"),
    #                         r.get("b_cell_temperature_highest"),
    #                         r.get("c_cell_temperature_highest"),
    #                     ]

    #                     soh_vals = [v for v in soh_vals if v is not None]
    #                     soc_vals = [v for v in soc_vals if v is not None]
    #                     temp_vals = [v for v in temp_vals if v is not None]

    #                     if soh_vals:
    #                         final_soh = sum(soh_vals) / len(soh_vals)
    #                     if soc_vals:
    #                         final_soc = sum(soc_vals) / len(soc_vals)
    #                     if temp_vals:
    #                         final_temp = max(temp_vals)

    #                 # -------- Store Values --------
    #                 if final_soh is not None:
    #                     spv_stats[key]["soh_total"] += float(final_soh)
    #                     spv_stats[key]["soh_count"] += 1

    #                 if final_soc is not None:
    #                     spv_stats[key]["soc_total"] += float(final_soc)
    #                     spv_stats[key]["soc_count"] += 1

    #                 if final_temp is not None:
    #                     spv_stats[key]["max_temp"] = max(
    #                         spv_stats[key]["max_temp"],
    #                         float(final_temp)
    #                     )

    #             # Stop early if no more pages
    #             pagination = response_json.get("pagination", {})
    #             if not pagination.get("has_next"):
    #                 break

    # except Exception as e:
    #     logger.error(f"[dashboard] BMS fetch failed: {e}")
    #     return render(request, "dashboard/dashboard.html", {"error": str(e)})

    # # ---------------- ENERGY EFFICIENCY ----------------
    # efficiency_stats = {}

    # for vendor, spv_name in all_vendor_spv_pairs:

    #     key = f"{vendor.upper()} - {spv_name}"

    #     records = _fetch_energy_efficiency_data(vendor, spv_name)

    #     if not records:
    #         continue

    #     # Filter same as battery_energy_consumption
    #     filtered = [
    #         r for r in records
    #         if float(r.get("distance_km") or 0) >= 10
    #         and float(r.get("total_discharge_percent") or 0) >= 10
    #     ]

    #     if not filtered:
    #         continue

    #     eff_vals = [
    #         float(r["energy_efficiency_kwh_per_km"])
    #         for r in filtered
    #         if r.get("energy_efficiency_kwh_per_km") is not None
    #     ]

    #     total_distance = sum(float(r.get("distance_km") or 0) for r in filtered)

    #     efficiency_stats[key] = {
    #         "avg_efficiency": round(sum(eff_vals) / len(eff_vals), 2)
    #         if eff_vals else None,
    #         "total_distance": round(total_distance, 1),
    #     }

    # # ---------------- FINAL RESPONSE LIST ----------------
    # spv_data_list = []

    # for key, values in spv_stats.items():

    #     eff = efficiency_stats.get(key, {})

    #     spv_data_list.append({
    #         "name": key,
    #         "vehicle_count": len(values["vehicles"]),
    #         "avg_soh": round(values["soh_total"] / values["soh_count"], 1)
    #                    if values["soh_count"] else 0,
    #         "avg_soc": round(values["soc_total"] / values["soc_count"], 1)
    #                    if values["soc_count"] else 0,
    #         "max_temp": values["max_temp"],
    #         "avg_efficiency": eff.get("avg_efficiency"),
    #         "total_distance": eff.get("total_distance"),
    #     })

    # spv_data_list = sorted(
    #     spv_data_list,
    #     key=lambda x: x["vehicle_count"],
    #     reverse=True
    # )

    # context = {
    #     "spv_data_list": spv_data_list,
    #     "spv_labels": [x["name"] for x in spv_data_list],
    #     "spv_avg_soh": [x["avg_soh"] for x in spv_data_list],
    #     "spv_avg_soc": [x["avg_soc"] for x in spv_data_list],
    #     "spv_vehicle_count": [x["vehicle_count"] for x in spv_data_list],
    #     "spv_max_temp": [x["max_temp"] for x in spv_data_list],
    #     "total_vehicles": _fetch_total_vehicle_count(),  # ← only addition
    # }

    return render(request, "dashboard/dashboard.html")