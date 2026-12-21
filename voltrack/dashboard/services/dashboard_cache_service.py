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

projects = ['ULTRATECH', 'MBMT', 'UMT', 'NAGPUR', 'VECV', 'STAR_CEMENT', 'GTI', 'JM_BAXI', 'JINDAL_STEEL_CEMENT']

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
    'JM_BAXI': 36,
    'GTI': 30,
    'JINDAL_STEEL_CEMENT': 25,
}


# Live cache key timeout: 3 hours (10800s) — comfortably longer than the 2-hour
# refresh interval so the key never expires between scheduled runs, but short
# enough that data from a dead scheduler ages out instead of lingering.
_CACHE_KEY  = "dashboard:kpis"
_CACHE_TTL  = 10800  # 3 hours

# Last-known-good backup: the newest payload in which EVERY KPI was fetched
# successfully. A run that had to carry values forward does not overwrite it, so
# this key always holds genuinely complete data rather than a partial snapshot.
# Kept far longer than the live key so a run of consecutive failures still has
# something to fall back on.
_BACKUP_KEY = "dashboard:kpis:last_good"
_BACKUP_TTL = 604800  # 7 days


# Display format for the "* Last updated …" marker shown on carried-forward KPIs.
_STALE_TS_FMT = "%d %b %Y, %I:%M %p"


def _format_stale_ts(iso_ts):
    """Render an ISO timestamp for the dashboard's stale-value marker."""
    if not iso_ts:
        return None
    try:
        return datetime.fromisoformat(iso_ts).strftime(_STALE_TS_FMT)
    except (TypeError, ValueError):
        return None


def format_display_ts(iso_ts):
    """Public wrapper: render a stored ISO timestamp for the UI."""
    return _format_stale_ts(iso_ts)


def _nested_get(data, path):
    """Look up a dotted 'field.PROJECT' path in a nested dict."""
    for part in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(part)
    return data


def _nested_set(data, path, value):
    """Assign a dotted 'field.PROJECT' path in a nested dict, creating levels."""
    parts = path.split(".")
    for part in parts[:-1]:
        data = data.setdefault(part, {})
    data[parts[-1]] = value


def _has_value(value):
    """
    True if a cached value is worth carrying forward.

    Falsy scalars are treated as absent because the dashboard renders 0 as N/A.
    Dicts (the temperature {"avg", "max"} entries) need their contents checked —
    an all-zero dict is truthy in Python but is still "no data", and carrying it
    forward would put a "* Last updated" marker under a card showing N/A.
    """
    if isinstance(value, dict):
        return any(_has_value(v) for v in value.values())
    return bool(value)


def _carry_forward(new_value, prev_value, fresh, field, ctx):
    """
    Return the new value if this refresh actually produced data for the field,
    otherwise fall back to the previously cached value.

    A KPI is only overwritten once new data has been fetched successfully — a
    failed/empty API call must never wipe a good value down to 0, because the
    dashboard renders 0 as "N/A". Anything carried forward is recorded in
    ctx["stale_since"] with the time it was actually fetched, so the dashboard
    can mark that card as not-current instead of passing stale data off as live.
    """
    if fresh:
        return new_value
    if _has_value(prev_value):
        ctx["stale_fields"].append(field)
        # If the value was already stale last run, keep pointing at the original
        # successful fetch rather than resetting the clock to the failed refresh.
        _nested_set(
            ctx["stale_since"], field,
            _nested_get(ctx["prev_stale_since"], field) or ctx["prev_updated"],
        )
        return prev_value
    return new_value


def get_cached_dashboard_kpis():
    """
    Read the dashboard payload, preferring the live key and falling back to the
    last-known-good backup if the live key has expired.
    """
    return cache.get(_CACHE_KEY) or cache.get(_BACKUP_KEY)


def clear_dashboard_cache():
    """
    Drop both the live and last-known-good cache keys. The next dashboard
    load falls through to the on-demand background refresh in
    dashboard/views/dashboard.py and recomputes from scratch.
    """
    cache.delete(_CACHE_KEY)
    cache.delete(_BACKUP_KEY)


def refresh_dashboard_cache():
    """
    Refresh the dashboard KPI cache using a stale-while-refresh strategy.

    The new data is built completely before the live cache key is replaced, and
    the merge is done per-project/per-KPI: a value is only replaced once its API
    call has returned real data. Any KPI whose fetch failed or came back empty
    keeps its previously cached value instead of collapsing to 0 (which the
    dashboard renders as "N/A"). If the refresh fails outright the existing
    cached value is left untouched.
    """
    logger.info("[DashboardCache] Starting cache refresh…")
    # Previous payload is the fallback source for anything this run fails to fetch.
    prev = get_cached_dashboard_kpis() or {}
    prev_active = prev.get("active_vehicle_counts", {}) or {}
    prev_soh    = prev.get("average_soh_values", {}) or {}
    prev_eff    = prev.get("average_efficiency_values", {}) or {}
    prev_temps  = prev.get("project_temperatures", {}) or {}
    stale_fields = []
    ctx = {
        "stale_fields":     stale_fields,
        "stale_since":      {},
        "prev_stale_since": prev.get("stale_since", {}) or {},
        # Displayed on any card serving a value from this earlier refresh.
        "prev_updated":     _format_stale_ts(prev.get("last_updated")),
    }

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
        # fetch_active_vehicle_kpi() returns None when the upstream API fails —
        # distinct from a successful call that legitimately reports 0.
        try:
            active_vehicle_data = fetch_active_vehicle_kpi()
        except Exception as e:
            logger.warning(f"[DashboardCache] Active vehicle API call failed: {e}")
            active_vehicle_data = None

        raw_active_counts = (active_vehicle_data or {}).get("total_vehicles", {}) or {}

        # Normalize keys: project name -> lowercase with underscore (matches API response keys)
        # A 0 here is indistinguishable from a partial vendor failure and renders
        # as N/A anyway, so treat it as "no data" and keep the previous count.
        active_vehicle_counts = {}
        for p in projects:
            count = raw_active_counts.get(p.lower(), 0) or 0
            active_vehicle_counts[p] = _carry_forward(
                count, prev_active.get(p), count > 0,
                f"active_vehicle_counts.{p}", ctx,
            )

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

        # soh_count/eff_count > 0 is the success signal: it is only non-zero if at
        # least one vendor call for that project returned usable records.
        average_soh_values = {
            p: _carry_forward(
                round(soh_sum[p] / soh_count[p], 2) if soh_count[p] > 0 else 0,
                prev_soh.get(p), soh_count[p] > 0,
                f"average_soh_values.{p}", ctx,
            )
            for p in projects
        }
        average_efficiency_values = {
            p: _carry_forward(
                round(eff_sum[p] / eff_count[p], 3) if eff_count[p] > 0 else 0,
                prev_eff.get(p), eff_count[p] > 0,
                f"average_efficiency_values.{p}", ctx,
            )
            for p in projects
        }

        yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
        try:
            fleet_temp_data = fetch_fleet_average_temperature(
                projects=projects,
                start_date=yesterday,
                end_date=yesterday,
            ) or {}
        except Exception as e:
            logger.warning(f"[DashboardCache] Fleet temperature API call failed: {e}")
            fleet_temp_data = {}

        # fetch_fleet_average_temperature swallows per-project failures and reports
        # them as {"avg": 0, "max": 0}, so merge entry-by-entry.
        raw_temps = fleet_temp_data.get("project_temperatures", {}) or {}
        project_temperatures = {}
        for p in projects:
            entry = raw_temps.get(p) or {}
            has_temp = bool(entry.get("avg") or entry.get("max"))
            project_temperatures[p] = _carry_forward(
                {"avg": entry.get("avg", 0) or 0, "max": entry.get("max", 0) or 0},
                prev_temps.get(p), has_temp,
                f"project_temperatures.{p}", ctx,
            )

        fleet_avg_temp = fleet_temp_data.get("fleet_average_temperature", 0) or 0
        fleet_avg_temp = _carry_forward(
            fleet_avg_temp, prev.get("fleet_average_temperature"), fleet_avg_temp > 0,
            "fleet_average_temperature", ctx,
        )
        temperature_date = _carry_forward(
            fleet_temp_data.get("date"), prev.get("temperature_date"),
            bool(raw_temps), "temperature_date", ctx,
        )

        # Build new payload completely before touching the live key.
        new_data = {
            "active_vehicle_counts":    active_vehicle_counts,
            "total_vehicle_counts":     TOTAL_VEHICLE_COUNTS,
            "average_soh_values":       average_soh_values,
            "average_efficiency_values": average_efficiency_values,
            "fleet_average_temperature": fleet_avg_temp,
            "project_temperatures":     project_temperatures,
            "temperature_date":         temperature_date,
            "last_updated":             datetime.now().isoformat(),
            # Fields served from the previous refresh because this run could not
            # fetch them. Empty list == everything on the dashboard is fresh.
            "stale_fields":             stale_fields,
            # Same information keyed for template lookup, e.g.
            # stale_since.average_soh_values.VECV -> "10 Aug 2026, 02:30 PM".
            # Present only for carried-forward values; the card renders a
            # "* Last updated …" marker when its entry is set.
            "stale_since":              ctx["stale_since"],
        }

        # Atomic promotion: single write, so readers never see a half-built payload.
        cache.set(_CACHE_KEY, new_data, timeout=_CACHE_TTL)

        if not stale_fields:
            # This run fetched everything, so the previous payload has nothing
            # left to contribute — replace the last-known-good backup outright
            # and let the old values expire with it.
            cache.set(_BACKUP_KEY, new_data, timeout=_BACKUP_TTL)
        else:
            # Some values were carried forward. Leave the backup pointing at the
            # last complete snapshot rather than overwriting it with a partial
            # one, so "last good" keeps meaning what it says.
            logger.warning(
                f"[DashboardCache] Cache refreshed with {len(stale_fields)} carried-forward "
                f"value(s) (API did not return data): {', '.join(stale_fields)}. "
                f"Backup key left at the last complete snapshot."
            )
        logger.info(
            f"[DashboardCache] Cache refreshed successfully. "
            f"last_updated={new_data['last_updated']}, ttl={_CACHE_TTL}s, "
            f"stale={len(stale_fields)}"
        )
        return new_data

    except Exception as e:
        logger.error(f"[DashboardCache] Refresh failed — existing cache preserved. Error: {e}")
        raise