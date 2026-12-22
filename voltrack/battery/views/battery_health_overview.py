from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from dashboard.services.project_access import spv_override_allowed
from django.conf import settings
from django.core.cache import cache
from battery.services.voltrack_api_service import VoltrackAPIService, SOH_PROJECT_VENDOR_MAP
from collections import defaultdict
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math

import requests
from dashboard.spv_registry import derived, SPV_REGISTRY, projects_where, projects_with

logger = logging.getLogger(__name__)

# Shown to users; the real exception (with the API URL) goes to the server log only.
API_ERROR_MESSAGE = "The data service is temporarily unavailable. Please try again in a few minutes."


OVERVIEW_CACHE_TTL_SECONDS = 120

DEFAULT_HISTORY_LOOKBACK_DAYS = 60
STALE_HISTORY_LOOKBACK_DAYS = 365

# Lifetime SOH chart: how far back to look and how long to cache the
# weekly-downsampled per-vehicle series.
LIFETIME_LOOKBACK_DAYS = 730
LIFETIME_CACHE_TTL_SECONDS = 600

# Fast-degradation analysis: how far back to look, and the shape of the fit.
# The raw daily-SOH pull is slow (tens of seconds for a full fleet-year), so the
# result is cached and the section loads over AJAX behind a spinner.
DEGRADATION_LOOKBACK_DAYS = 365
DEGRADATION_CACHE_TTL_SECONDS = 900
# SOH is downsampled to 2 points per week (first/second half) before fitting.
DEGRADATION_MIN_POINTS = 6          # need this many half-week points to fit
DEGRADATION_MIN_SPAN_DAYS = 42      # ...spread over at least this long
DEGRADATION_ROBUST_Z = 3.0          # a true outlier sits this many MAD-sigmas out
DEGRADATION_MIN_RATE = 0.5          # ...and loses at least this much, in %SOH/month
DEGRADATION_CHART_SERIES = 6        # categorical slots available for the chart
# When no vehicle is a statistical outlier (a tightly-grouped fleet), fall back to
# ranking so the section still answers "who is degrading fastest".
DEGRADATION_TOP_N = 10
# Noise handling. Raw SOH carries sensor dropouts (isolated multi-point drops that
# recover immediately) on top of quantization jitter, so the series is despiked with
# a rolling median before fitting, then smoothed for display only.
DEGRADATION_DESPIKE_WINDOW = 5
DEGRADATION_SMOOTH_WINDOW = 5
DEGRADATION_SPIKE_THRESHOLD = 0.5   # |raw - despiked| beyond this counts as a spike
# Fleet median line: ignore half-week buckets covering less than this share of the
# fitted fleet, which otherwise produce wild endpoints from a handful of vehicles.
DEGRADATION_MIN_BUCKET_SHARE = 0.2

# Projects that use the new /analytics/daily-soh endpoint. The vendor paired with
# each SPV lives in SOH_PROJECT_VENDOR_MAP (intangles / eka / propel).
NEW_API_PROJECTS = derived(lambda: projects_where('soh_new_api'))
# Projects that need a wider lookback because their SOH data is not updated regularly.
STALE_API_PROJECTS = derived(lambda: projects_where('soh_stale'))

# Fleets whose telematics don't report SoH yet: the page shows "Coming soon" and
# none of its data endpoints call the SOH API.
COMING_SOON_PROJECTS = derived(lambda: set(SPV_REGISTRY) - projects_with('soh'))


def _is_coming_soon(project):
    return str(project or '').strip().upper() in COMING_SOON_PROJECTS

# Odometer floors. MBMT/UMT report odometer values that only become trustworthy
# once the vehicle has real distance on it, so anything at or below the floor is
# treated as "not reported" instead of being shown or plotted.
ODOMETER_MIN_BY_PROJECT = derived(lambda: {spv: c.odometer_floor for spv, c in SPV_REGISTRY.items() if c.odometer_floor})


def _get_history_lookback_days(selected_project):
    if selected_project in STALE_API_PROJECTS:
        return STALE_HISTORY_LOOKBACK_DAYS
    return DEFAULT_HISTORY_LOOKBACK_DAYS


def _apply_odometer_floor(odometer, selected_project):
    """Suppress odometer readings below the project's floor.

    Returns ``(odometer, suppressed)``. ``suppressed`` marks a value that was
    hidden on purpose, so callers can keep it out of the "SOH but no odometer"
    data-quality count — the reading exists, we just don't trust it.
    """
    if odometer is None:
        return None, False

    floor = ODOMETER_MIN_BY_PROJECT.get(str(selected_project or '').strip().upper())
    if floor is not None and odometer <= floor:
        return None, True
    return odometer, False


def _display_or_na(value):
    if value is None:
        return 'NA'
    text = str(value).strip()
    return text if text else 'NA'


def _parse_float_or_none(value):
    try:
        if value in (None, ''):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_soh(raw_soh):
    """Normalize SOH from API into 0-100 percentage."""
    try:
        soh = float(raw_soh)
    except (TypeError, ValueError):
        return 0.0

    # Handle APIs that return SOH as fraction (0-1)
    if 0 < soh <= 1.5:
        soh *= 100

    # Handle scaled integer formats (e.g., 985 -> 98.5, 9850 -> 98.5)
    if soh > 100:
        if soh <= 1000:
            soh /= 10
        else:
            soh /= 100

    return round(max(0.0, min(100.0, soh)), 2)


def _get_status_from_health_status(raw_status):
    """Map API health status text to UI classes."""
    status = str(raw_status or "").strip().lower()

    if status in {"healthy", "good", "normal", "ok"}:
        return "healthy", "green", "healthy"
    if status in {"warning", "warn", "moderate", "degraded", "attention"}:
        return "warning", "yellow", "warning"
    if status in {"critical", "poor", "bad", "severe", "danger"}:
        return "critical", "red", "critical"

    return None, None, None


def _classify_status(soh, raw_status):
    """Classify status using API status first, then SOH thresholds.

    ``soh`` of None means the vehicle reported no SOH at all. Those vehicles are
    'unknown' (shown as NA) rather than critical — a missing reading is not the
    same as a bad one.
    """
    status_class, status_color, health_status = _get_status_from_health_status(raw_status)
    if status_class:
        return status_class, status_color, health_status

    if soh is None:
        return "unknown", "gray", "NA"

    if soh >= 80:
        return "healthy", "green", "healthy"
    if soh >= 50:
        return "warning", "yellow", "warning"
    return "critical", "red", "critical"


def _soh_or_none(raw_soh):
    """Normalized SOH, or None when the API gave us nothing numeric."""
    if _parse_float_or_none(raw_soh) is None:
        return None
    return _normalize_soh(raw_soh)


def _table_sort_key(row):
    """Default Battery Details ordering.

    Group 0: has SOH but no odometer — surfaced first, since these are the
             vehicles missing from the SOH vs Odometer scatter.
    Group 1: fully reported vehicles.
    Group 2: no SOH at all (status NA) — parked at the bottom.
    Within every group, lowest SOH first.
    """
    soh = row.get('soh_value')
    odometer = row.get('odometer_value')
    if soh is None:
        group = 2
    elif odometer is None:
        group = 0
    else:
        group = 1
    return (group, soh if soh is not None else 0, row.get('registration_number_sort') or '')


def _fetch_new_api_data(selected_project, start_date=None, end_date=None):
    """
    Fetch SOH data from the new /analytics/daily-soh endpoint with pagination.
    If start_date/end_date are None the call will omit date filters and
    instead iterate pagination cursors until all pages are fetched.

    Returns (vehicles_dict, raw_data) where vehicles_dict is keyed by
    registration_number with the latest record, and raw_data is the full list.
    """
    raw_data = []
    params = {
        'spv': selected_project,
        'limit': 2000,
    }

    # Ensure API receives start_date/end_date: default to last 7 days if omitted
    if start_date is None or end_date is None:
        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=7)

    params['start_date'] = start_date.strftime('%Y-%m-%d')
    params['end_date'] = end_date.strftime('%Y-%m-%d')

    # initial call
    resp = VoltrackAPIService().get_vehicle_soh_daily_new(**params)
    if isinstance(resp, dict):
        raw_data.extend(resp.get('data', []) if isinstance(resp.get('data', []), list) else [])
        pagination = resp.get('pagination', {}) or {}
    else:
        # if service returns list
        raw_data.extend(resp if isinstance(resp, list) else [])
        pagination = {}

    # paginate using cursor when provided
    while pagination.get('has_next') and pagination.get('next_cursor'):
        params['cursor'] = pagination.get('next_cursor')
        pg = VoltrackAPIService().get_vehicle_soh_daily_new(**params)
        if isinstance(pg, dict):
            raw_data.extend(pg.get('data', []) if isinstance(pg.get('data', []), list) else [])
            pagination = pg.get('pagination', {}) or {}
        else:
            break

    # Build latest-record-per-vehicle dict (pick newest dt)
    vehicles_dict = {}
    for record in raw_data:
        reg_num = record.get('registration_number')
        if not reg_num:
            continue

        existing = vehicles_dict.get(reg_num)
        if not existing:
            vehicles_dict[reg_num] = record
            continue

        existing_dt = existing.get('dt') or ''
        current_dt = record.get('dt') or ''
        if current_dt > existing_dt:
            vehicles_dict[reg_num] = record

    return vehicles_dict, raw_data


def _get_table_vendor(selected_project):
    project = str(selected_project or '').strip().upper()
    if project in SOH_PROJECT_VENDOR_MAP:
        return SOH_PROJECT_VENDOR_MAP[project].upper()
    configured_vendor = getattr(settings, 'VOLTRACK_VENDOR', 'INTANGLES') or 'INTANGLES'
    return configured_vendor.upper()


def _fetch_all_soh_table_data(selected_project):
    """Fetch the latest fleet SOH rows for the overview table only.

    For NEW_API_PROJECTS uses /analytics/daily-soh/all-soh
    without any date filter, paginating via cursor until all records are fetched.
    Each vehicle is deduplicated to its latest dt entry.
    For other projects falls back to get_all_vehicle_soh_latest.
    """
    spv = selected_project.lower()
    vendor = _get_table_vendor(selected_project)

    if selected_project.upper() in NEW_API_PROJECTS:
        # Use the all-soh endpoint (no date range) and let the service paginate
        resp = VoltrackAPIService().get_all_vehicle_soh_latest(
            spv=selected_project,
            vendor=vendor.lower(),
            limit=200,
        )
        all_rows = resp.get('data', []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])

        # Deduplicate: keep only the latest dt per registration_number
        latest_per_vehicle = {}
        for record in all_rows:
            reg = record.get('registration_number')
            if not reg:
                continue
            existing = latest_per_vehicle.get(reg)
            if not existing or (record.get('dt') or '') > (existing.get('dt') or ''):
                latest_per_vehicle[reg] = record
        raw_rows = list(latest_per_vehicle.values())
    else:
        resp = VoltrackAPIService().get_all_vehicle_soh_latest(
            spv=spv,
            vendor=vendor,
            limit=5000,
        )
        raw_rows = resp.get('data', []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])

    table_rows = []
    for record in raw_rows:
        reg_num = record.get('registration_number')
        if not reg_num:
            continue

        soh_value = _soh_or_none(record.get('soh'))
        status_class, status_color, health_status = _classify_status(soh_value, record.get('health_status'))
        odometer_value = _parse_float_or_none(record.get('odometer'))
        if odometer_value is not None and odometer_value <= 0:
            odometer_value = None
        odometer_value, odometer_suppressed = _apply_odometer_floor(odometer_value, selected_project)

        if soh_value is None:
            soh_display = 'NA'
        else:
            soh_display = f"{soh_value:.2f}".rstrip('0').rstrip('.')

        table_rows.append({
            'registration_number': _display_or_na(reg_num),
            'registration_number_sort': str(reg_num).strip().lower(),
            'vendor': _display_or_na(record.get('vendor')),
            'spv': _display_or_na(record.get('spv')),
            'spv_sort': str(record.get('spv') or '').strip().lower(),
            'soh_value': soh_value,
            'soh_display': soh_display,
            'health_status': _display_or_na(health_status),
            'status_class': status_class,
            'status_color': status_color,
            'odometer_value': odometer_value,
            'odometer_display': 'NA' if odometer_value is None else f"{odometer_value:,.0f}",
            # Has a real SOH but no odometer — highlighted and pinned to the top.
            # A reading hidden by the project floor is not a reporting gap.
            'missing_odometer': soh_value is not None and odometer_value is None and not odometer_suppressed,
            'snapshot_datetime': _display_or_na(record.get('dt')),
            'snapshot_datetime_sort': str(record.get('dt') or '').strip(),
        })

    return sorted(table_rows, key=_table_sort_key)


def _fetch_old_api_data(selected_project, vendor, start_date, end_date):
    """
    Fetch SOH + distance data from the original API endpoints in parallel.
    Returns (vehicles_dict, raw_data, distance_dict).
    """
    with ThreadPoolExecutor(max_workers=2) as executor:
        soh_future = executor.submit(
            VoltrackAPIService().get_vehicle_soh_daily,
            start_date=start_date.strftime('%Y-%m-%d'),
            end_date=end_date.strftime('%Y-%m-%d'),
            spv=selected_project,
        )
        distance_future = executor.submit(
            VoltrackAPIService().get_latest_vehicle_distance,
            vendor=vendor,
            spv=selected_project,
        )

        soh_data = soh_future.result()

        distance_data = None
        try:
            distance_data = distance_future.result()
        except Exception as e:
            pass

    raw_data = soh_data.get('data', []) if isinstance(soh_data, dict) else []

    # Build distance lookup
    distance_dict = {}
    if distance_data and 'data' in distance_data:
        for record in distance_data['data']:
            reg_num  = record.get('registration_number')
            distance = record.get('total_vehicle_distance')

            if not reg_num:
                continue

            try:
                distance = float(distance)
            except (TypeError, ValueError):
                continue

            if reg_num not in distance_dict:
                distance_dict[reg_num] = distance
            else:
                if distance > 0 and distance_dict[reg_num] == 0:
                    distance_dict[reg_num] = distance
                elif distance > distance_dict[reg_num]:
                    distance_dict[reg_num] = distance

    # Build latest-record-per-vehicle dict
    vehicles_dict = {}
    for record in raw_data:
        reg_num = record.get('registration_number')
        if not reg_num:
            continue

        if reg_num not in vehicles_dict:
            vehicles_dict[reg_num] = record
        else:
            existing_time = datetime.fromisoformat(vehicles_dict[reg_num]['snapshot_datetime'])
            current_time  = datetime.fromisoformat(record['snapshot_datetime'])
            if current_time > existing_time:
                vehicles_dict[reg_num] = record

    return vehicles_dict, raw_data, distance_dict


def _compute_moving_average(daily_soh_dict, window=7):
    """
    Compute a simple moving average over daily average SOH values.

    Args:
        daily_soh_dict: dict of {date_str: [soh_values]}
        window: number of days for the moving average

    Returns:
        List of {date, moving_avg} dicts sorted by date.
    """
    sorted_dates = sorted(daily_soh_dict.keys())
    daily_avgs = []
    for d in sorted_dates:
        values = daily_soh_dict[d]
        if values:
            daily_avgs.append({'date': d, 'avg': sum(values) / len(values)})

    result = []
    for i, item in enumerate(daily_avgs):
        start       = max(0, i - window + 1)
        window_vals = [daily_avgs[j]['avg'] for j in range(start, i + 1)]
        result.append({
            'date':        item['date'],
            'moving_avg':  round(sum(window_vals) / len(window_vals), 2),
        })

    return result


def _compute_soh_outliers(scatter_plot_data):
    """
    Compute mean and std dev of SOH values, then flag vehicles
    that fall outside mean ± 2*std as outliers.

    SOH is physically bounded to [0, 100], so:
      - upper_bound is clamped to min(mean + 2*std, 100)
      - lower_bound is clamped to max(mean - 2*std, 0)
      - When the raw upper bound exceeds 100, no vehicle can be an
        "above" outlier (since SOH cannot exceed 100 by definition).
        Only below-lower-bound outliers are flagged in that scenario.

    Returns:
        dict with keys: mean, std, raw_upper, raw_lower,
                        upper_bound, lower_bound, upper_clamped, lower_clamped,
                        outliers (list), inliers (list)
    """
    if len(scatter_plot_data) < 3:
        return None

    soh_values = [item['soh'] for item in scatter_plot_data]
    n          = len(soh_values)
    mean       = sum(soh_values) / n
    variance   = sum((x - mean) ** 2 for x in soh_values) / n
    std        = math.sqrt(variance)

    raw_upper = round(mean + 2 * std, 2)
    raw_lower = round(mean - 2 * std, 2)

    upper_bound = min(raw_upper, 100.0)
    lower_bound = max(raw_lower, 0.0)

    upper_clamped = raw_upper > 100.0
    lower_clamped = raw_lower < 0.0

    outliers = []
    inliers  = []
    for item in scatter_plot_data:
        soh       = item['soh']
        deviation = round((soh - mean) / std, 2) if std > 0 else 0
        enriched  = {
            **item,
            'deviation': deviation,
            'mean':      round(mean, 2),
            'std':       round(std, 2),
        }

        is_below_outlier = soh < lower_bound
        is_above_outlier = (not upper_clamped) and (soh > upper_bound)

        if is_above_outlier or is_below_outlier:
            enriched['outlier_direction'] = 'above' if is_above_outlier else 'below'
            outliers.append(enriched)
        else:
            inliers.append(enriched)

    return {
        'mean':          round(mean, 2),
        'std':           round(std, 2),
        'raw_upper':     raw_upper,
        'raw_lower':     raw_lower,
        'upper_bound':   round(upper_bound, 2),
        'lower_bound':   round(lower_bound, 2),
        'upper_clamped': upper_clamped,
        'lower_clamped': lower_clamped,
        'outliers':      outliers,
        'inliers':       inliers,
    }


@login_required
def battery_health_overview(request):
    """
    View for displaying battery health overview dashboard.
    Shows summary statistics and detailed battery health metrics.
    Uses selected_project from session (set by context processor).

    Routing logic — all NEW_API_PROJECTS use the /analytics/daily-soh endpoint
    (odometer included), each with its own vendor:
      - ULTRATECH   → intangles
      - NAGPUR      → eka
      - MBMT, UMT   → eka (365-day lookback; odometer shown only above 80,000 km)
      - STAR_CEMENT → propel
    Any other project falls back to legacy get_vehicle_soh_daily +
    get_latest_vehicle_distance.
    """

    selected_project = request.session.get('selected_project', 'ULTRATECH')

    if _is_coming_soon(selected_project):
        return render(request, 'battery/battery_health_overview.html', {
            'coming_soon':      True,
            'selected_project': selected_project,
            'total_vehicles':   0,
            'health_distribution': {'healthy': 0, 'warning': 0, 'critical': 0, 'unknown': 0},
            'history_window_label': '',
        })

    # v11: MBMT/UMT/STAR_CEMENT moved onto the daily-SOH endpoint, MBMT/UMT
    # odometer floored — old cached contexts are not comparable.
    cache_key      = f"battery_health_overview:v11:{selected_project}"
    cached_context = cache.get(cache_key)
    if cached_context:
        return render(request, 'battery/battery_health_overview.html', cached_context)

    def _format_datetime(dt_string):
        if not dt_string:
            return 'N/A'
        try:
            dt = datetime.fromisoformat(dt_string.replace('+05:30', ''))
            return dt.strftime('%b %d, %Y')
        except (ValueError, AttributeError):
            return dt_string

    def _format_date(dt_string):
        if not dt_string:
            return 'N/A'
        try:
            dt = datetime.strptime(dt_string, '%Y-%m-%d')
            return dt.strftime('%b %d, %Y')
        except (ValueError, AttributeError):
            return dt_string

    context = {
        'total_vehicles':              0,
        'healthy_count':               0,
        'warning_count':               0,
        'critical_count':              0,
        'unknown_count':               0,
        'avg_fleet_soh':               0,
        'battery_data':                [],
        'table_data':                  [],
        'table_missing_odometer':      0,
        'table_no_data':               0,
        'health_distribution':         {'healthy': 0, 'warning': 0, 'critical': 0, 'unknown': 0},
        'trend_data':                  [],
        'scatter_data':                [],
        'scatter_missing_odometer':    0,
        'moving_average_data':         [],
        'outlier_stats':               None,
        'error_message':               None,
        'selected_project':            selected_project,
        'history_window_days':         _get_history_lookback_days(selected_project),
    }
    context['history_window_label'] = f"Last {context['history_window_days']} Days"

    try:
        vendor = getattr(settings, 'VOLTRACK_VENDOR', 'intangles')

        end_date   = datetime.now().date()
        days_back  = _get_history_lookback_days(selected_project)
        start_date = end_date - timedelta(days=days_back)

        use_new_api = selected_project in NEW_API_PROJECTS

        # ------------------------------------------------------------------ #
        #  Fetch data from the appropriate API                                #
        # ------------------------------------------------------------------ #
        if use_new_api:
            if selected_project in STALE_API_PROJECTS:
                # These fleets report SOH sporadically — the endpoint's default
                # 7-day window would come back empty, so pull the full lookback.
                vehicles_dict, raw_data = _fetch_new_api_data(
                    selected_project, start_date, end_date
                )
            else:
                # Use the new API without date filters and paginate via cursor
                vehicles_dict, raw_data = _fetch_new_api_data(selected_project)
            distance_dict = {}
        else:
            vehicles_dict, raw_data, distance_dict = _fetch_old_api_data(
                selected_project, vendor, start_date, end_date
            )

        # Debug logging for date range and data collection
        unique_dates = set()
        for record in raw_data:
            try:
                if use_new_api:
                    date_key = record.get('dt', '')
                else:
                    snapshot_dt = datetime.fromisoformat(record['snapshot_datetime'])
                    date_key = snapshot_dt.date().strftime('%Y-%m-%d')
                if date_key:
                    unique_dates.add(date_key)
            except (ValueError, TypeError):
                pass

        if not vehicles_dict:
            cache.set(cache_key, context, OVERVIEW_CACHE_TTL_SECONDS)
            return render(request, 'battery/battery_health_overview.html', context)

        # ------------------------------------------------------------------ #
        #  Process each vehicle's latest record                               #
        # ------------------------------------------------------------------ #
        context['total_vehicles'] = len(vehicles_dict)

        healthy_count  = 0
        warning_count  = 0
        critical_count = 0
        unknown_count  = 0

        battery_details    = []
        scatter_plot_data  = []
        # Vehicles with valid SOH but no odometer reading — kept off the scatter.
        scatter_missing_odometer = 0

        for reg_num, vehicle in vehicles_dict.items():
            # None when the vehicle reported no SOH at all — such vehicles are
            # classified NA, not critical.
            soh               = _soh_or_none(vehicle.get('soh'))
            api_health_status = vehicle.get('health_status', 'unknown')

            # Odometer stays None when the API gives us nothing usable so the
            # scatter plot can skip the vehicle instead of plotting it at 0 km.
            if use_new_api:
                odometer = _parse_float_or_none(vehicle.get('odometer'))
            else:
                odometer = _parse_float_or_none(distance_dict.get(reg_num))
            if odometer is not None and odometer <= 0:
                odometer = None
            odometer, odometer_suppressed = _apply_odometer_floor(odometer, selected_project)

            formatted_date = (
                _format_date(vehicle.get('dt', ''))
                if use_new_api
                else _format_datetime(vehicle.get('snapshot_datetime', ''))
            )

            status_class, status_color, health_status = _classify_status(soh, api_health_status)

            if status_class == 'healthy':
                healthy_count += 1
            elif status_class == 'warning':
                warning_count += 1
            elif status_class == 'critical':
                critical_count += 1
            else:
                unknown_count += 1

            battery_details.append({
                'registration_number': reg_num,
                'vendor':              vehicle.get('vendor', 'N/A'),
                'spv':                 vehicle.get('spv', 'N/A'),
                'odometer':            round(odometer, 2) if odometer is not None else None,
                'odometer_suppressed': odometer_suppressed,
                'soh':                 soh,
                'health_status':       health_status,
                'status_class':        status_class,
                'status_color':        status_color,
                'snapshot_datetime':   formatted_date,
                'charge_cycles':       'N/A',
                'current_soc':         'N/A',
                'temperature':         'N/A',
            })

            # Plot only vehicles that have both a real SOH and a real odometer
            # reading; missing/NA odometer vehicles are left off the chart.
            if soh and soh > 0 and odometer is not None:
                scatter_plot_data.append({
                    'registration_number': reg_num,
                    'soh':                 float(soh),
                    'odometer':            round(odometer, 2),
                    'status_color':        status_color,
                })
            elif soh and soh > 0 and not odometer_suppressed:
                scatter_missing_odometer += 1

        context['healthy_count']  = healthy_count
        context['warning_count']  = warning_count
        context['critical_count'] = critical_count
        context['unknown_count']  = unknown_count
        context['battery_data']   = sorted(
            battery_details,
            key=lambda x: (x['soh'] is None, x['soh'] if x['soh'] is not None else 0),
        )

        # The all-SOH endpoint only serves projects on the new API
        table_data = []
        if use_new_api:
            try:
                table_data = _fetch_all_soh_table_data(selected_project)
            except Exception:
                table_data = []

        # Fall back to battery_details when the all-SOH endpoint returned nothing
        if not table_data:
            table_data = sorted(
                (
                    {
                        'registration_number': _display_or_na(item.get('registration_number')),
                        'registration_number_sort': str(item.get('registration_number') or '').strip().lower(),
                        'vendor': _display_or_na(item.get('vendor')),
                        'spv': _display_or_na(item.get('spv')),
                        'spv_sort': str(item.get('spv') or '').strip().lower(),
                        'soh_value': item.get('soh'),
                        'soh_display': f"{item.get('soh'):.2f}".rstrip('0').rstrip('.') if item.get('soh') is not None else 'NA',
                        'health_status': _display_or_na(item.get('health_status')),
                        'status_class': item.get('status_class', 'unknown'),
                        'status_color': item.get('status_color', 'gray'),
                        'odometer_value': item.get('odometer'),
                        'odometer_display': 'NA' if item.get('odometer') is None else f"{float(item.get('odometer')):,.0f}",
                        'missing_odometer': (
                            item.get('soh') is not None
                            and item.get('odometer') is None
                            and not item.get('odometer_suppressed')
                        ),
                        'snapshot_datetime': _display_or_na(item.get('snapshot_datetime')),
                        'snapshot_datetime_sort': str(item.get('snapshot_datetime') or '').strip(),
                    }
                    for item in battery_details
                ),
                key=_table_sort_key,
            )

        context['table_data'] = table_data
        context['table_missing_odometer'] = sum(1 for r in table_data if r.get('missing_odometer'))
        context['table_no_data'] = sum(1 for r in table_data if r.get('soh_value') is None)

        scatter_plot_data_sorted  = sorted(scatter_plot_data, key=lambda x: x['soh'])
        context['scatter_data']      = scatter_plot_data_sorted
        context['scatter_data_json'] = json.dumps(scatter_plot_data_sorted)

        if scatter_plot_data_sorted:
            min_soh        = min(item['soh'] for item in scatter_plot_data_sorted)
            scatter_y_min  = max(0, round(min_soh - 1, 1))
        else:
            scatter_y_min = 0

        context['scatter_y_min'] = scatter_y_min
        context['scatter_y_max'] = 100
        context['scatter_missing_odometer'] = scatter_missing_odometer

        reported_soh = [v['soh'] for v in battery_details if v['soh'] is not None]
        if reported_soh:
            context['avg_fleet_soh'] = round(sum(reported_soh) / len(reported_soh), 1)

        context['health_distribution'] = {
            'healthy':  healthy_count,
            'warning':  warning_count,
            'critical': critical_count,
            'unknown':  unknown_count,
        }

        # ------------------------------------------------------------------ #
        #  Trend data + Moving Average (30-day daily SOH)                     #
        # ------------------------------------------------------------------ #
        daily_soh = defaultdict(list)
        for record in raw_data:
            try:
                if use_new_api:
                    date_key = record.get('dt', '')
                    if not date_key:
                        continue
                else:
                    snapshot_dt = datetime.fromisoformat(record['snapshot_datetime'])
                    date_key    = snapshot_dt.date().strftime('%Y-%m-%d')

                soh_value = record.get('soh')
                if soh_value is not None:
                    daily_soh[date_key].append(float(soh_value))
            except (ValueError, TypeError) as e:
                continue

        # Build trend_data with all 30 days (filling in missing dates)
        trend_data = []
        current_date = start_date
        while current_date <= end_date:
            date_key = current_date.strftime('%Y-%m-%d')
            soh_values = daily_soh.get(date_key, [])
            avg_soh = sum(soh_values) / len(soh_values) if soh_values else 0
            trend_data.append({
                'date':          date_key,
                'avg_soh':       round(avg_soh, 2),
                'vehicle_count': len(soh_values),
            })
            current_date += timedelta(days=1)

        context['trend_data']   = trend_data
        context['trend_labels'] = [item['date']    for item in trend_data]
        context['trend_values'] = [item['avg_soh'] for item in trend_data]

        moving_avg_data              = _compute_moving_average(daily_soh, window=7)
        context['moving_average_data'] = moving_avg_data
        context['moving_average_json'] = json.dumps(moving_avg_data)

        # ------------------------------------------------------------------ #
        #  Outlier Detection                                                  #
        # ------------------------------------------------------------------ #
        outlier_stats = _compute_soh_outliers(scatter_plot_data_sorted)
        if outlier_stats:
            context['outlier_stats']      = outlier_stats
            context['outlier_stats_json'] = json.dumps(outlier_stats)
        else:
            context['outlier_stats']      = None
            context['outlier_stats_json'] = 'null'

    except Exception:
        logger.exception('battery health overview page failed to load')
        context['error_message'] = API_ERROR_MESSAGE

    # Don't cache a failure, or a retry would keep showing the error after the API recovers.
    if not context.get('error_message'):
        cache.set(cache_key, context, OVERVIEW_CACHE_TTL_SECONDS)

    return render(request, 'battery/battery_health_overview.html', context)


@login_required
def fleet_soh_trend_60d_api(request):
    """AJAX endpoint: return 60-day fleet average SOH trend as JSON."""
    selected_project = request.session.get('selected_project', 'ULTRATECH')

    if _is_coming_soon(selected_project):
        return JsonResponse({'coming_soon': True})

    cache_key = f"fleet_soh_trend_60d:v2:{selected_project}"
    cached = cache.get(cache_key)
    if cached:
        return JsonResponse(cached, safe=False)

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=_get_history_lookback_days(selected_project))
    use_new_api = selected_project in NEW_API_PROJECTS

    try:
        raw_data = []
        if use_new_api:
            resp = VoltrackAPIService().get_vehicle_soh_daily_new(
                start_date=start_date.strftime('%Y-%m-%d'),
                end_date=end_date.strftime('%Y-%m-%d'),
                spv=selected_project,
                limit=2000,
            )
            raw_data = resp.get('data', []) if isinstance(resp, dict) else []
            pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
            while pagination.get('has_next') and pagination.get('next_cursor'):
                pg = VoltrackAPIService().get_vehicle_soh_daily_new(
                    start_date=start_date.strftime('%Y-%m-%d'),
                    end_date=end_date.strftime('%Y-%m-%d'),
                    spv=selected_project,
                    limit=2000,
                    cursor=pagination.get('next_cursor'),
                )
                raw_data.extend(pg.get('data', []) if isinstance(pg, dict) else [])
                pagination = pg.get('pagination', {}) if isinstance(pg, dict) else {}
        else:
            vendor = getattr(settings, 'VOLTRACK_VENDOR', 'intangles')
            resp = VoltrackAPIService().get_vehicle_soh_daily(
                start_date=start_date.strftime('%Y-%m-%d'),
                end_date=end_date.strftime('%Y-%m-%d'),
                spv=selected_project,
                vendor=vendor,
            )
            raw_data = resp.get('data', []) if isinstance(resp, dict) else []
            pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
            while pagination.get('has_next') and pagination.get('next_cursor'):
                pg = VoltrackAPIService().get_vehicle_soh_daily(
                    start_date=start_date.strftime('%Y-%m-%d'),
                    end_date=end_date.strftime('%Y-%m-%d'),
                    spv=selected_project,
                    vendor=vendor,
                    cursor=pagination.get('next_cursor'),
                )
                raw_data.extend(pg.get('data', []) if isinstance(pg, dict) else [])
                pagination = pg.get('pagination', {}) if isinstance(pg, dict) else {}

        daily_soh = defaultdict(list)
        for record in raw_data:
            try:
                if use_new_api:
                    date_key = record.get('dt', '')
                else:
                    snapshot_dt = datetime.fromisoformat(record['snapshot_datetime'])
                    date_key = snapshot_dt.date().strftime('%Y-%m-%d')
                soh_val = record.get('soh', 0)
                if date_key and soh_val:
                    daily_soh[date_key].append(_normalize_soh(soh_val))
            except (ValueError, TypeError):
                continue

        result = []
        current = start_date
        while current <= end_date:
            dk = current.strftime('%Y-%m-%d')
            vals = daily_soh.get(dk, [])
            avg = round(sum(vals) / len(vals), 2) if vals else None
            result.append({'date': dk, 'avg_soh': avg, 'count': len(vals)})
            current += timedelta(days=1)

        cache.set(cache_key, result, OVERVIEW_CACHE_TTL_SECONDS)
        return JsonResponse(result, safe=False)

    except requests.exceptions.RequestException:
        logger.exception('battery health overview API upstream request failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=502)
    except Exception:
        logger.exception('battery health overview API failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=500)


def _fetch_soh_history_records(selected_project, start_date, end_date, registration_number=None):
    """Fetch raw SOH daily records for a project/date-range, following pagination.

    Mirrors the fetch+paginate logic used by the trend/history endpoints and
    returns the flat list of raw records (caller is responsible for shaping).
    """
    use_new_api = selected_project in NEW_API_PROJECTS
    raw_data = []

    if use_new_api:
        base_kwargs = dict(
            start_date=start_date.strftime('%Y-%m-%d'),
            end_date=end_date.strftime('%Y-%m-%d'),
            spv=selected_project,
            limit=2000,
        )
        if registration_number:
            base_kwargs['registration_number'] = registration_number

        resp = VoltrackAPIService().get_vehicle_soh_daily_new(**base_kwargs)
        raw_data = resp.get('data', []) if isinstance(resp, dict) else []
        pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
        while pagination.get('has_next') and pagination.get('next_cursor'):
            pg = VoltrackAPIService().get_vehicle_soh_daily_new(
                cursor=pagination.get('next_cursor'), **base_kwargs
            )
            raw_data.extend(pg.get('data', []) if isinstance(pg, dict) else [])
            pagination = pg.get('pagination', {}) if isinstance(pg, dict) else {}
    else:
        vendor = getattr(settings, 'VOLTRACK_VENDOR', 'intangles')
        base_kwargs = dict(
            start_date=start_date.strftime('%Y-%m-%d'),
            end_date=end_date.strftime('%Y-%m-%d'),
            spv=selected_project,
            vendor=vendor,
        )
        if registration_number:
            base_kwargs['registration_number'] = registration_number

        resp = VoltrackAPIService().get_vehicle_soh_daily(**base_kwargs)
        raw_data = resp.get('data', []) if isinstance(resp, dict) else []
        pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
        while pagination.get('has_next') and pagination.get('next_cursor'):
            pg = VoltrackAPIService().get_vehicle_soh_daily(
                cursor=pagination.get('next_cursor'), **base_kwargs
            )
            raw_data.extend(pg.get('data', []) if isinstance(pg, dict) else [])
            pagination = pg.get('pagination', {}) if isinstance(pg, dict) else {}

    return raw_data


@login_required
def fleet_soh_lifetime_api(request):
    """AJAX endpoint: per-vehicle lifetime SOH, downsampled to one point per week.

    Returns a dict keyed by registration_number, each mapping to a chronologically
    sorted list of {date, soh} points (weekly average SOH dated at the latest day
    seen that week). Intended for the all-vehicles lifetime SOH line chart.
    """
    selected_project = request.session.get('selected_project', 'ULTRATECH')

    if _is_coming_soon(selected_project):
        return JsonResponse({'coming_soon': True})

    cache_key = f"fleet_soh_lifetime:v1:{selected_project}"
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse(cached, safe=False)

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=LIFETIME_LOOKBACK_DAYS)
    use_new_api = selected_project in NEW_API_PROJECTS

    try:
        raw_data = _fetch_soh_history_records(selected_project, start_date, end_date)

        # per_vehicle_week[reg][(iso_year, iso_week)] = [(date, soh), ...]
        per_vehicle_week = defaultdict(lambda: defaultdict(list))
        for record in raw_data:
            try:
                reg = record.get('registration_number')
                if not reg:
                    continue
                if use_new_api:
                    date_str = record.get('dt', '')
                    record_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else None
                else:
                    record_date = datetime.fromisoformat(record['snapshot_datetime']).date()
                if not record_date:
                    continue
                soh = _normalize_soh(record.get('soh', 0))
                if soh > 0:
                    iso = record_date.isocalendar()
                    per_vehicle_week[reg][(iso[0], iso[1])].append((record_date, soh))
            except (ValueError, TypeError):
                continue

        result = {}
        for reg, weeks in per_vehicle_week.items():
            points = []
            for week_key in sorted(weeks.keys()):
                entries = weeks[week_key]
                avg_soh = round(sum(s for _, s in entries) / len(entries), 2)
                rep_date = max(d for d, _ in entries)
                points.append({'date': rep_date.strftime('%Y-%m-%d'), 'soh': avg_soh})
            points.sort(key=lambda p: p['date'])
            if points:
                result[reg] = points

        cache.set(cache_key, result, LIFETIME_CACHE_TTL_SECONDS)
        return JsonResponse(result, safe=False)

    except requests.exceptions.RequestException:
        logger.exception('battery health overview API upstream request failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=502)
    except Exception:
        logger.exception('battery health overview API failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=500)


def _half_week_key(record_date):
    """Bucket a date into one of two bins per ISO week (Mon-Thu / Fri-Sun).

    Downsampling to 2 points per week keeps the per-vehicle series small enough
    to fit and to ship to the browser, while still resolving a trend.
    """
    iso_year, iso_week, iso_weekday = record_date.isocalendar()
    return (iso_year, iso_week, 0 if iso_weekday <= 4 else 1)


def _downsample_half_weekly(entries):
    """Collapse [(date, soh), ...] into chronological half-week average points."""
    buckets = defaultdict(list)
    for record_date, soh in entries:
        buckets[_half_week_key(record_date)].append((record_date, soh))

    points = []
    for key in sorted(buckets.keys()):
        bucket = buckets[key]
        points.append({
            'date': max(d for d, _ in bucket),
            'soh': sum(s for _, s in bucket) / len(bucket),
        })
    return points


def _rolling_median(values, window):
    """Centered rolling median.

    Kills isolated sensor dropouts (a single half-week reading that collapses and
    recovers) without dragging the trend the way a mean would. The window shrinks
    at the series edges so the first and last points stay anchored.
    """
    half = window // 2
    n = len(values)
    return [_median(values[max(0, i - half):min(n, i + half + 1)]) for i in range(n)]


def _triangular_smooth(values, window):
    """Centered weighted moving average with triangular weights.

    Applied for display only — it turns the quantization staircase into a readable
    curve. A symmetric kernel preserves a linear trend, so the drawn line stays
    faithful to the fitted rate.
    """
    half = window // 2
    n = len(values)
    smoothed = []
    for i in range(n):
        total = 0.0
        weight_total = 0.0
        for offset in range(-half, half + 1):
            j = i + offset
            if 0 <= j < n:
                weight = half + 1 - abs(offset)
                total += values[j] * weight
                weight_total += weight
        smoothed.append(total / weight_total if weight_total else values[i])
    return smoothed


def _linear_fit(points):
    """Least-squares fit of SOH against days elapsed.

    Returns (slope_per_day, r_squared) or (None, None) when the fit is degenerate
    (all samples on the same day).
    """
    base = points[0]['date']
    xs = [(p['date'] - base).days for p in points]
    ys = [p['soh'] for p in points]
    n = len(points)

    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None, None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx

    syy = sum((y - mean_y) ** 2 for y in ys)
    r_squared = (sxy ** 2) / (sxx * syy) if syy > 0 else 1.0
    return slope, r_squared


def _median(values):
    ordered = sorted(values)
    n = len(ordered)
    if not n:
        return 0.0
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _robust_spread(values, center):
    """MAD-based sigma estimate, falling back to stdev when the MAD collapses.

    A median/MAD pair is used instead of mean/stdev so that the very vehicles we
    are hunting for do not inflate the threshold that is meant to catch them.
    """
    mad = _median([abs(v - center) for v in values])
    if mad > 0:
        return 1.4826 * mad
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    return math.sqrt(sum((v - mean) ** 2 for v in values) / n)


@login_required
def fleet_soh_degradation_api(request):
    """AJAX endpoint: vehicles whose SOH is falling faster than the rest of the fleet.

    For every vehicle the last year of daily SOH is downsampled to two points per
    week and fitted with a least-squares line. The per-vehicle slope (expressed as
    %SOH lost per 30 days) is compared against the fleet's median slope using a
    MAD-based robust z-score; a vehicle is flagged when it is both statistically
    apart from the fleet and losing a meaningful amount of SOH.

    Response: {'flagged': [...], 'series': [...], 'fleet_median': [...], 'stats': {...}}
    """
    selected_project = request.session.get('selected_project', 'ULTRATECH')

    if _is_coming_soon(selected_project):
        return JsonResponse({'coming_soon': True})

    cache_key = f"fleet_soh_degradation:v1:{selected_project}"
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse(cached, safe=False)

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=DEGRADATION_LOOKBACK_DAYS)
    use_new_api = selected_project in NEW_API_PROJECTS

    try:
        raw_data = _fetch_soh_history_records(selected_project, start_date, end_date)

        # Collect (date, soh) per vehicle
        per_vehicle = defaultdict(list)
        for record in raw_data:
            reg = record.get('registration_number')
            if not reg:
                continue
            try:
                if use_new_api:
                    date_str = record.get('dt', '')
                    if not date_str:
                        continue
                    record_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                else:
                    record_date = datetime.fromisoformat(record['snapshot_datetime']).date()
            except (ValueError, TypeError):
                continue

            soh = _soh_or_none(record.get('soh'))
            if soh is not None and soh > 0:
                per_vehicle[reg].append((record_date, soh))

        # Fit every vehicle that has enough history to be worth fitting
        fits = []
        skipped = 0
        for reg, entries in per_vehicle.items():
            points = _downsample_half_weekly(entries)
            span_days = (points[-1]['date'] - points[0]['date']).days if points else 0
            if len(points) < DEGRADATION_MIN_POINTS or span_days < DEGRADATION_MIN_SPAN_DAYS:
                skipped += 1
                continue

            # Despike before fitting: a single dropout otherwise wrecks both the
            # slope and the R². Smoothing is cosmetic and never feeds the fit.
            raw_values = [p['soh'] for p in points]
            clean_values = _rolling_median(raw_values, DEGRADATION_DESPIKE_WINDOW)
            smooth_values = _triangular_smooth(clean_values, DEGRADATION_SMOOTH_WINDOW)
            spike_count = sum(
                1 for raw, clean in zip(raw_values, clean_values)
                if abs(raw - clean) >= DEGRADATION_SPIKE_THRESHOLD
            )
            for point, raw, clean, smooth in zip(points, raw_values, clean_values, smooth_values):
                point['raw'] = raw
                point['clean'] = clean
                point['smooth'] = smooth

            slope, r_squared = _linear_fit(
                [{'date': p['date'], 'soh': p['clean']} for p in points]
            )
            if slope is None:
                skipped += 1
                continue

            fits.append({
                'registration_number': reg,
                # Positive = losing SOH. Reported per 30 days.
                'rate_per_month': -slope * 30.0,
                'r_squared': r_squared,
                'points': points,
                'span_days': span_days,
                'sample_count': len(points),
                'spike_count': spike_count,
                'first_soh': points[0]['clean'],
                'latest_soh': points[-1]['clean'],
                'first_date': points[0]['date'],
                'latest_date': points[-1]['date'],
            })

        result = {
            'flagged': [],
            'series': [],
            'fleet_median': [],
            'stats': {
                'analysed': len(fits),
                'skipped': skipped,
                'window_days': DEGRADATION_LOOKBACK_DAYS,
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d'),
                'fleet_median_rate': 0.0,
                'threshold_rate': 0.0,
                'flagged_count': 0,
                'outlier_count': 0,
                'selection_mode': 'none',
            },
        }

        if len(fits) < 3:
            result['stats']['insufficient'] = True
            cache.set(cache_key, result, DEGRADATION_CACHE_TTL_SECONDS)
            return JsonResponse(result, safe=False)

        rates = [f['rate_per_month'] for f in fits]
        fleet_median_rate = _median(rates)
        spread = _robust_spread(rates, fleet_median_rate)

        # Both gates must hold: statistically apart from the fleet, and actually
        # losing enough SOH to matter. The floor stops a flat fleet from flagging noise.
        threshold_rate = max(
            fleet_median_rate + DEGRADATION_ROBUST_Z * spread,
            DEGRADATION_MIN_RATE,
        )

        sorted_rates = sorted(rates)
        ranked = []
        for fit in fits:
            rate = fit['rate_per_month']
            robust_z = (rate - fleet_median_rate) / spread if spread > 0 else None
            latest_soh = fit['latest_soh']
            months_to_80 = (latest_soh - 80.0) / rate if rate > 0 and latest_soh > 80 else None
            # Share of the fleet degrading more slowly than this vehicle.
            slower = sum(1 for r in sorted_rates if r < rate)
            ranked.append({
                'registration_number': fit['registration_number'],
                'rate_per_month': round(rate, 3),
                'rate_per_year': round(rate * 12, 2),
                'vs_fleet': round(rate - fleet_median_rate, 3),
                'times_fleet': round(rate / fleet_median_rate, 2) if fleet_median_rate > 0 else None,
                'robust_z': round(robust_z, 2) if robust_z is not None else None,
                'percentile': round(100.0 * slower / len(sorted_rates)),
                'is_outlier': rate >= threshold_rate,
                'r_squared': round(fit['r_squared'], 3),
                'latest_soh': round(latest_soh, 2),
                'first_soh': round(fit['first_soh'], 2),
                'soh_drop': round(fit['first_soh'] - latest_soh, 2),
                'months_to_80': round(months_to_80, 1) if months_to_80 is not None else None,
                'sample_count': fit['sample_count'],
                'span_days': fit['span_days'],
                'spike_count': fit['spike_count'],
                'first_date': fit['first_date'].strftime('%Y-%m-%d'),
                'latest_date': fit['latest_date'].strftime('%Y-%m-%d'),
            })

        ranked.sort(key=lambda f: f['rate_per_month'], reverse=True)

        # Prefer genuine statistical outliers. A tightly-grouped fleet produces
        # none, so fall back to the worst performers by rank and label the section
        # accordingly rather than showing an empty chart.
        outliers = [row for row in ranked if row['is_outlier']]
        if outliers:
            flagged = outliers
            selection_mode = 'outlier'
        else:
            flagged = [row for row in ranked[:DEGRADATION_TOP_N] if row['rate_per_month'] > 0]
            selection_mode = 'top'

        # Trajectories for the chart — only the worst few, one per categorical slot.
        fits_by_reg = {f['registration_number']: f for f in fits}
        for row in flagged[:DEGRADATION_CHART_SERIES]:
            fit = fits_by_reg[row['registration_number']]
            result['series'].append({
                'registration_number': row['registration_number'],
                'rate_per_month': row['rate_per_month'],
                # 'soh' is the smoothed line that gets drawn; 'raw' is kept so the
                # tooltip can still show the reading the smoothing came from.
                'points': [
                    {
                        'date': p['date'].strftime('%Y-%m-%d'),
                        'soh': round(p['smooth'], 2),
                        'raw': round(p['raw'], 2),
                    }
                    for p in fit['points']
                ],
            })

        # Fleet reference line: median across all fitted vehicles per half-week,
        # built from despiked values and smoothed the same way as the series.
        fleet_buckets = defaultdict(list)
        for fit in fits:
            for point in fit['points']:
                fleet_buckets[_half_week_key(point['date'])].append((point['date'], point['clean']))

        min_bucket_size = max(2, int(len(fits) * DEGRADATION_MIN_BUCKET_SHARE))
        median_dates = []
        median_values = []
        for key in sorted(fleet_buckets.keys()):
            bucket = fleet_buckets[key]
            # Thin buckets (typically the first and last, partially reported) swing
            # wildly and would put a false step on the reference line.
            if len(bucket) < min_bucket_size:
                continue
            median_dates.append(max(d for d, _ in bucket))
            median_values.append(_median([s for _, s in bucket]))

        for record_date, value in zip(
            median_dates, _triangular_smooth(median_values, DEGRADATION_SMOOTH_WINDOW)
        ):
            result['fleet_median'].append({
                'date': record_date.strftime('%Y-%m-%d'),
                'soh': round(value, 2),
            })

        result['flagged'] = flagged
        result['stats'].update({
            'fleet_median_rate': round(fleet_median_rate, 3),
            'fleet_worst_rate': round(max(rates), 3),
            'fleet_best_rate': round(min(rates), 3),
            'threshold_rate': round(threshold_rate, 3),
            'flagged_count': len(flagged),
            'outlier_count': len(outliers),
            'selection_mode': selection_mode,
            'spikes_removed': sum(f['spike_count'] for f in fits),
        })

        cache.set(cache_key, result, DEGRADATION_CACHE_TTL_SECONDS)
        return JsonResponse(result, safe=False)

    except requests.exceptions.RequestException:
        logger.exception('battery health overview API upstream request failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=502)
    except Exception:
        logger.exception('battery health overview API failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=500)


@login_required
@spv_override_allowed
def vehicle_soh_history_api(request):
    """AJAX endpoint: return 60-day per-vehicle SOH history as JSON."""
    reg_num = request.GET.get('registration_number', '').strip().upper()
    if not reg_num:
        return JsonResponse({'error': 'registration_number is required'}, status=400)

    # Accept spv override from GET param so AJAX callers can pass it explicitly
    spv_param = request.GET.get('spv', '').strip().upper()
    selected_project = spv_param if spv_param else request.session.get('selected_project', 'ULTRATECH')

    if _is_coming_soon(selected_project):
        return JsonResponse({'coming_soon': True})

    # Optional rolling-window override (tear-sheet time filter). Falls back to the
    # per-project default lookback so existing callers are unaffected.
    lookback_days = _get_history_lookback_days(selected_project)
    days_param = request.GET.get('days', '').strip()
    if days_param:
        try:
            lookback_days = max(1, min(int(float(days_param)), 1825))
        except (ValueError, TypeError):
            pass

    cache_key = f"vehicle_soh_history:v2:{selected_project}:{reg_num}:{lookback_days}"
    cached = cache.get(cache_key)
    if cached:
        return JsonResponse(cached, safe=False)

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=lookback_days)
    use_new_api = selected_project in NEW_API_PROJECTS

    try:
        raw_data = []
        if use_new_api:
            resp = VoltrackAPIService().get_vehicle_soh_daily_new(
                start_date=start_date.strftime('%Y-%m-%d'),
                end_date=end_date.strftime('%Y-%m-%d'),
                spv=selected_project,
                registration_number=reg_num,
                limit=2000,
            )
            raw_data = resp.get('data', []) if isinstance(resp, dict) else []
            pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
            while pagination.get('has_next') and pagination.get('next_cursor'):
                pg = VoltrackAPIService().get_vehicle_soh_daily_new(
                    start_date=start_date.strftime('%Y-%m-%d'),
                    end_date=end_date.strftime('%Y-%m-%d'),
                    spv=selected_project,
                    registration_number=reg_num,
                    limit=2000,
                    cursor=pagination.get('next_cursor'),
                )
                raw_data.extend(pg.get('data', []) if isinstance(pg, dict) else [])
                pagination = pg.get('pagination', {}) if isinstance(pg, dict) else {}
        else:
            vendor = getattr(settings, 'VOLTRACK_VENDOR', 'intangles')
            resp = VoltrackAPIService().get_vehicle_soh_daily(
                start_date=start_date.strftime('%Y-%m-%d'),
                end_date=end_date.strftime('%Y-%m-%d'),
                spv=selected_project,
                vendor=vendor,
                registration_number=reg_num,
            )
            raw_data = resp.get('data', []) if isinstance(resp, dict) else []
            pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
            while pagination.get('has_next') and pagination.get('next_cursor'):
                pg = VoltrackAPIService().get_vehicle_soh_daily(
                    start_date=start_date.strftime('%Y-%m-%d'),
                    end_date=end_date.strftime('%Y-%m-%d'),
                    spv=selected_project,
                    vendor=vendor,
                    registration_number=reg_num,
                    cursor=pagination.get('next_cursor'),
                )
                raw_data.extend(pg.get('data', []) if isinstance(pg, dict) else [])
                pagination = pg.get('pagination', {}) if isinstance(pg, dict) else {}

        day_soh = {}
        for record in raw_data:
            try:
                if use_new_api:
                    date_key = record.get('dt', '')
                else:
                    snapshot_dt = datetime.fromisoformat(record['snapshot_datetime'])
                    date_key = snapshot_dt.date().strftime('%Y-%m-%d')
                soh = _normalize_soh(record.get('soh', 0))
                if date_key and soh > 0:
                    if date_key not in day_soh or soh > day_soh[date_key]:
                        day_soh[date_key] = soh
            except (ValueError, TypeError):
                continue

        result = sorted(
            [{'date': d, 'soh': s} for d, s in day_soh.items()],
            key=lambda x: x['date']
        )

        cache.set(cache_key, result, OVERVIEW_CACHE_TTL_SECONDS)
        return JsonResponse(result, safe=False)

    except requests.exceptions.RequestException:
        logger.exception('battery health overview API upstream request failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=502)
    except Exception:
        logger.exception('battery health overview API failed: %s', request.path)
        return JsonResponse({'error': API_ERROR_MESSAGE}, status=500)