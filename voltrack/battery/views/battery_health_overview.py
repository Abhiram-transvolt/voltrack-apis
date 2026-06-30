from django.shortcuts import render
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.cache import cache
from battery.services.voltrack_api_service import VoltrackAPIService
from collections import defaultdict
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import json
import math


OVERVIEW_CACHE_TTL_SECONDS = 120

DEFAULT_HISTORY_LOOKBACK_DAYS = 60
STALE_HISTORY_LOOKBACK_DAYS = 365

# Lifetime SOH chart: how far back to look and how long to cache the
# weekly-downsampled per-vehicle series.
LIFETIME_LOOKBACK_DAYS = 730
LIFETIME_CACHE_TTL_SECONDS = 600

# Projects that use the new /analytics/daily-soh endpoint
NEW_API_PROJECTS = {'ULTRATECH', 'NAGPUR'}
# Projects that need a wider lookback because their SOH data is not updated regularly.
STALE_API_PROJECTS = {'MBMT', 'UMT'}


def _get_history_lookback_days(selected_project):
    if selected_project in STALE_API_PROJECTS:
        return STALE_HISTORY_LOOKBACK_DAYS
    return DEFAULT_HISTORY_LOOKBACK_DAYS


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
    """Classify status using API status first, then SOH thresholds."""
    status_class, status_color, health_status = _get_status_from_health_status(raw_status)
    if status_class:
        return status_class, status_color, health_status

    if soh >= 80:
        return "healthy", "green", "healthy"
    if soh >= 50:
        return "warning", "yellow", "warning"
    return "critical", "red", "critical"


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
    vendor_map = {
        'ULTRATECH': 'INTANGLES',
        'NAGPUR': 'EKA',
    }
    configured_vendor = getattr(settings, 'VOLTRACK_VENDOR', 'INTANGLES') or 'INTANGLES'
    return vendor_map.get(selected_project.upper(), configured_vendor).upper()


def _fetch_all_soh_table_data(selected_project):
    """Fetch the latest fleet SOH rows for the overview table only.

    For NEW_API_PROJECTS (ULTRATECH, NAGPUR) uses /analytics/daily-soh/all-soh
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

        raw_soh = record.get('soh')
        soh_value = _normalize_soh(raw_soh)
        status_class, status_color, health_status = _classify_status(soh_value, record.get('health_status'))
        odometer_value = _parse_float_or_none(record.get('odometer'))

        if raw_soh in (None, ''):
            soh_display = 'NA'
        else:
            soh_display = f"{soh_value:.2f}".rstrip('0').rstrip('.')

        table_rows.append({
            'registration_number': _display_or_na(reg_num),
            'registration_number_sort': str(reg_num).strip().lower(),
            'vendor': _display_or_na(record.get('vendor')),
            'spv': _display_or_na(record.get('spv')),
            'spv_sort': str(record.get('spv') or '').strip().lower(),
            'soh_value': soh_value if raw_soh not in (None, '') else None,
            'soh_display': soh_display,
            'health_status': _display_or_na(health_status),
            'status_class': status_class,
            'status_color': status_color,
            'odometer_value': odometer_value,
            'odometer_display': 'NA' if odometer_value is None else f"{odometer_value:,.0f}",
            'snapshot_datetime': _display_or_na(record.get('dt')),
            'snapshot_datetime_sort': str(record.get('dt') or '').strip(),
        })

    return sorted(
        table_rows,
        key=lambda item: (
            item['soh_value'] is None,
            item['soh_value'] if item['soh_value'] is not None else 0,
            item['registration_number_sort'],
        ),
    )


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

    Routing logic:
      - ULTRATECH, NAGPUR  → new /analytics/daily-soh endpoint (odometer included)
      - MBMT, UMT          → legacy get_vehicle_soh_daily + get_latest_vehicle_distance
    """

    selected_project = request.session.get('selected_project', 'ULTRATECH')

    # v10: table uses all-soh endpoint (no date range) with dedup per vehicle
    cache_key      = f"battery_health_overview:v10:{selected_project}"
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
        'avg_fleet_soh':               0,
        'battery_data':                [],
        'table_data':                  [],
        'health_distribution':         {'healthy': 0, 'warning': 0, 'critical': 0},
        'trend_data':                  [],
        'scatter_data':                [],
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

        battery_details    = []
        scatter_plot_data  = []

        for reg_num, vehicle in vehicles_dict.items():
            soh               = _normalize_soh(vehicle.get('soh', 0))
            api_health_status = vehicle.get('health_status', 'unknown')

            if use_new_api:
                try:
                    odometer = float(vehicle.get('odometer', 0) or 0)
                except (TypeError, ValueError):
                    odometer = 0.0
            else:
                odometer = distance_dict.get(reg_num, 0)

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
            else:
                critical_count += 1

            battery_details.append({
                'registration_number': reg_num,
                'vendor':              vehicle.get('vendor', 'N/A'),
                'spv':                 vehicle.get('spv', 'N/A'),
                'odometer':            round(float(odometer), 2) if float(odometer) > 0 else None,
                'soh':                 soh,
                'health_status':       health_status,
                'status_class':        status_class,
                'status_color':        status_color,
                'snapshot_datetime':   formatted_date,
                'charge_cycles':       'N/A',
                'current_soc':         'N/A',
                'temperature':         'N/A',
            })

            if soh > 0:
                scatter_plot_data.append({
                    'registration_number': reg_num,
                    'soh':                 float(soh),
                    'odometer':            round(float(odometer), 2),
                    'status_color':        status_color,
                })

        context['healthy_count']  = healthy_count
        context['warning_count']  = warning_count
        context['critical_count'] = critical_count
        context['battery_data']   = sorted(battery_details, key=lambda x: x['soh'])

        # Only use the new all-SOH endpoint for ULTRATECH and NAGPUR
        table_data = []
        if use_new_api:
            try:
                table_data = _fetch_all_soh_table_data(selected_project)
            except Exception:
                table_data = []

        # Fall back to battery_details for all projects (including MBMT/UMT without new endpoint)
        if not table_data:
            table_data = [
                {
                    'registration_number': _display_or_na(item.get('registration_number')),
                    'registration_number_sort': str(item.get('registration_number') or '').strip().lower(),
                    'vendor': _display_or_na(item.get('vendor')),
                    'spv': _display_or_na(item.get('spv')),
                    'spv_sort': str(item.get('spv') or '').strip().lower(),
                    'soh_value': item.get('soh'),
                    'soh_display': f"{item.get('soh'):.2f}".rstrip('0').rstrip('.') if item.get('soh') is not None else 'NA',
                    'health_status': _display_or_na(item.get('health_status')),
                    'status_class': item.get('status_class', 'critical'),
                    'status_color': item.get('status_color', 'red'),
                    'odometer_value': item.get('odometer'),
                    'odometer_display': 'NA' if item.get('odometer') is None else f"{float(item.get('odometer')):,.0f}",
                    'snapshot_datetime': _display_or_na(item.get('snapshot_datetime')),
                    'snapshot_datetime_sort': str(item.get('snapshot_datetime') or '').strip(),
                }
                for item in sorted(battery_details, key=lambda x: (
                    x['soh'] is None,
                    x['soh'],
                    x['registration_number'],
                ))
            ]

        context['table_data'] = table_data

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

        if battery_details:
            total_soh             = sum(v['soh'] for v in battery_details)
            context['avg_fleet_soh'] = round(total_soh / len(battery_details), 1)

        context['health_distribution'] = {
            'healthy':  healthy_count,
            'warning':  warning_count,
            'critical': critical_count,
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

    except Exception as e:
        error_msg = f"Error fetching vehicle SOH data: {str(e)}"
        context['error_message'] = error_msg

    cache.set(cache_key, context, OVERVIEW_CACHE_TTL_SECONDS)

    return render(request, 'battery/battery_health_overview.html', context)


@login_required
def fleet_soh_trend_60d_api(request):
    """AJAX endpoint: return 60-day fleet average SOH trend as JSON."""
    selected_project = request.session.get('selected_project', 'ULTRATECH')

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

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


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

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def vehicle_soh_history_api(request):
    """AJAX endpoint: return 60-day per-vehicle SOH history as JSON."""
    reg_num = request.GET.get('registration_number', '').strip().upper()
    if not reg_num:
        return JsonResponse({'error': 'registration_number is required'}, status=400)

    # Accept spv override from GET param so AJAX callers can pass it explicitly
    spv_param = request.GET.get('spv', '').strip().upper()
    selected_project = spv_param if spv_param else request.session.get('selected_project', 'ULTRATECH')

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

    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)