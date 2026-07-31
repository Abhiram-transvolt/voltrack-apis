import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from django.core.cache import cache

from ..vendor_spv_list import VENDOR_SPV_LIST
from ..vendor_spv_list import VENDOR_SPV_LIST_SOH
from ..services.dashboard_kpi_services import (
    fetch_fleet_average_temperature,
    fetch_active_vehicle_kpi,
    fetch_average_soh_kpi,
    fetch_avg_efficiency_kpi,
)

logger = logging.getLogger(__name__)

projects = ['ULTRATECH', 'MBMT', 'UMT', 'NAGPUR', 'VECV', 'STAR_CEMENT', 'GTI', 'JM_BAXI']

# Total fleet size per project — the denominator shown in the "Active / Total
# vehicles" KPI card. This is fixed fleet capacity (contracted/rostered
# vehicle count), not something any live API reports, so it lives here as a
# single source of truth instead of being hardcoded per-project in the
# dashboard template. Update here when a project's fleet size changes.
TOTAL_VEHICLE_COUNTS = {
    'ULTRATECH': 70,
    'MBMT': 57,
    'UMT': 20,
    'NAGPUR': 250,
    'VECV': 65,
    'STAR_CEMENT': 5,
    'JM_BAXI': 18,
    'GTI': 30,
}


# Live cache key timeout: 5 hours (18000s) — longer than the 4-hour refresh
# interval so the live key never expires between scheduled runs.
_CACHE_KEY  = "dashboard:kpis"
_CACHE_TTL  = 18000  # 5 hours


def refresh_dashboard_cache():
    """
    Refresh the dashboard KPI cache using a stale-while-refresh strategy.

    The new data is built completely before the live cache key is replaced.
    If the refresh fails for any reason the existing cached value is left
    untouched so users never see an empty dashboard.
    """
    logger.info("[DashboardCache] Starting cache refresh…")
    try:
        eff_jobs = [
            (spv, vendor)
            for spv in projects
            for vendor in VENDOR_SPV_LIST.get(spv, [])
        ]
        soh_jobs = [
            (spv, vendor)
            for spv in projects
            for vendor in VENDOR_SPV_LIST_SOH.get(spv, [])
        ]
        active_vehicle_data = fetch_active_vehicle_kpi() or {}
        raw_active_counts = active_vehicle_data.get("total_vehicles", {})

        # Normalize keys: project name -> lowercase with underscore (matches API response keys)
        active_vehicle_counts = {
            p: raw_active_counts.get(p.lower(), 0)
            for p in projects
        }

        soh_sum   = {p: 0.0 for p in projects}
        soh_count = {p: 0   for p in projects}
        eff_sum   = {p: 0.0 for p in projects}
        eff_count = {p: 0   for p in projects}

        total_jobs = len(eff_jobs) + len(soh_jobs)
        with ThreadPoolExecutor(max_workers=min(total_jobs, 15) or 1) as executor:
            future_map = {}
            for spv, vendor in soh_jobs:
                future_map[executor.submit(fetch_average_soh_kpi,    spv=spv, vendor=vendor)]  = ("soh",    spv)
            for spv, vendor in eff_jobs:
                future_map[executor.submit(fetch_avg_efficiency_kpi, spv=spv, vendor=vendor)]  = ("eff",    spv)

            for future in as_completed(future_map):
                typ, spv = future_map[future]
                try:
                    result = future.result() or {}
                except Exception as e:
                    logger.warning(f"[DashboardCache] API call failed for {spv}: {e}")
                    continue

                try:
                    if typ == "soh":
                        avg = float(result.get("average_soh", 0) or 0)
                        cnt = int(result.get("count", 0) or 0)
                        if cnt > 0:
                            soh_sum[spv]   += avg * cnt
                            soh_count[spv] += cnt
                    elif typ == "eff":
                        avg = float(result.get("average_efficiency_kwh_per_km", 0) or 0)
                        cnt = int(result.get("count", 0) or 0)
                        if cnt > 0:
                            eff_sum[spv]   += avg * cnt
                            eff_count[spv] += cnt
                except Exception as e:
                    logger.warning(f"[DashboardCache] KPI processing failed for {spv}: {e}")

        average_soh_values = {
            p: round(soh_sum[p] / soh_count[p], 2) if soh_count[p] > 0 else 0
            for p in projects
        }
        average_efficiency_values = {
            p: round(eff_sum[p] / eff_count[p], 3) if eff_count[p] > 0 else 0
            for p in projects
        }

        yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
        fleet_temp_data = fetch_fleet_average_temperature(
            projects=projects,
            start_date=yesterday,
            end_date=yesterday,
        ) or {}

        # Build new payload completely before touching the live key.
        new_data = {
            "active_vehicle_counts":    active_vehicle_counts,
            "total_vehicle_counts":     TOTAL_VEHICLE_COUNTS,
            "average_soh_values":       average_soh_values,
            "average_efficiency_values": average_efficiency_values,
            "fleet_average_temperature": fleet_temp_data.get("fleet_average_temperature", 0),
            "project_temperatures":     fleet_temp_data.get("project_temperatures", {}),
            "temperature_date":         fleet_temp_data.get("date"),
            "last_updated":             datetime.now().isoformat(),
        }

        # Atomic promotion
        cache.set(_CACHE_KEY, new_data, timeout=_CACHE_TTL)
        logger.info(
            f"[DashboardCache] Cache refreshed successfully. "
            f"last_updated={new_data['last_updated']}, ttl={_CACHE_TTL}s"
        )

    except Exception as e:
        logger.error(f"[DashboardCache] Refresh failed — existing cache preserved. Error: {e}")
        raise