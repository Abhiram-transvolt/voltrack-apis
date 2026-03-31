from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.cache import cache
from battery.services.voltrack_api_service import VoltrackAPIService
from collections import defaultdict
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
import logging
import json
import math

logger = logging.getLogger(__name__)


OVERVIEW_CACHE_TTL_SECONDS = 120

# Projects that use the new /analytics/daily-soh endpoint
NEW_API_PROJECTS = {'ULTRATECH', 'NAGPUR'}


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


def _fetch_new_api_data(selected_project, start_date, end_date):
    """
    Fetch SOH data from the new /analytics/daily-soh endpoint.
    Returns (vehicles_dict, raw_data) where vehicles_dict is keyed by
    registration_number with the latest record, and raw_data is the full list.
    """
    soh_data = VoltrackAPIService().get_vehicle_soh_daily_new(
        start_date=start_date.strftime('%Y-%m-%d'),
        end_date=end_date.strftime('%Y-%m-%d'),
        spv=selected_project,
    )

    raw_data = soh_data.get('data', []) if isinstance(soh_data, dict) else []

    vehicles_dict = {}
    for record in raw_data:
        reg_num = record.get('registration_number')
        if not reg_num:
            continue

        if reg_num not in vehicles_dict:
            vehicles_dict[reg_num] = record
        else:
            existing_dt = vehicles_dict[reg_num].get('dt', '')
            current_dt = record.get('dt', '')
            if current_dt > existing_dt:
                vehicles_dict[reg_num] = record

    return vehicles_dict, raw_data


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
            logger.info(
                "Vehicle distance data fetched successfully for project %s",
                selected_project,
            )
        except Exception as e:
            logger.warning("Could not fetch distance data: %s", e)

    raw_data = soh_data.get('data', []) if isinstance(soh_data, dict) else []

    # Build distance lookup
    distance_dict = {}
    if distance_data and 'data' in distance_data:
        for record in distance_data['data']:
            reg_num = record.get('registration_number')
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
            current_time = datetime.fromisoformat(record['snapshot_datetime'])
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
        start = max(0, i - window + 1)
        window_vals = [daily_avgs[j]['avg'] for j in range(start, i + 1)]
        result.append({
            'date': item['date'],
            'moving_avg': round(sum(window_vals) / len(window_vals), 2),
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
    n = len(soh_values)
    mean = sum(soh_values) / n
    variance = sum((x - mean) ** 2 for x in soh_values) / n
    std = math.sqrt(variance)

    raw_upper = round(mean + 2 * std, 2)
    raw_lower = round(mean - 2 * std, 2)

    # Clamp to the physically valid SOH range [0, 100]
    upper_bound = min(raw_upper, 100.0)
    lower_bound = max(raw_lower, 0.0)

    upper_clamped = raw_upper > 100.0
    lower_clamped = raw_lower < 0.0

    outliers = []
    inliers = []
    for item in scatter_plot_data:
        soh = item['soh']
        deviation = round((soh - mean) / std, 2) if std > 0 else 0
        enriched = {
            **item,
            'deviation': deviation,
            'mean': round(mean, 2),
            'std': round(std, 2),
        }

        is_below_outlier = soh < lower_bound
        # Only flag "above" outliers when the upper bound wasn't clamped —
        # if raw_upper > 100, no real vehicle can exceed it so there are no
        # above-outliers by physics.
        is_above_outlier = (not upper_clamped) and (soh > upper_bound)

        if is_above_outlier or is_below_outlier:
            enriched['outlier_direction'] = 'above' if is_above_outlier else 'below'
            outliers.append(enriched)
        else:
            inliers.append(enriched)

    return {
        'mean': round(mean, 2),
        'std': round(std, 2),
        'raw_upper': raw_upper,
        'raw_lower': raw_lower,
        'upper_bound': round(upper_bound, 2),
        'lower_bound': round(lower_bound, 2),
        'upper_clamped': upper_clamped,
        'lower_clamped': lower_clamped,
        'outliers': outliers,
        'inliers': inliers,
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

    cache_key = f"battery_health_overview:v5:{selected_project}"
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
        'total_vehicles': 0,
        'healthy_count': 0,
        'warning_count': 0,
        'critical_count': 0,
        'avg_fleet_soh': 0,
        'battery_data': [],
        'health_distribution': {'healthy': 0, 'warning': 0, 'critical': 0},
        'trend_data': [],
        'scatter_data': [],
        'moving_average_data': [],
        'outlier_stats': None,
        'error_message': None,
        'selected_project': selected_project,
    }

    try:
        vendor = getattr(settings, 'VOLTRACK_VENDOR', 'intangles')

        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=30)

        use_new_api = selected_project in NEW_API_PROJECTS

        # ------------------------------------------------------------------ #
        #  Fetch data from the appropriate API                                #
        # ------------------------------------------------------------------ #
        if use_new_api:
            logger.info("Using new /analytics/daily-soh API for project %s", selected_project)
            vehicles_dict, raw_data = _fetch_new_api_data(selected_project, start_date, end_date)
            distance_dict = {}
        else:
            logger.info("Using legacy API for project %s", selected_project)
            vehicles_dict, raw_data, distance_dict = _fetch_old_api_data(
                selected_project, vendor, start_date, end_date
            )

        logger.info(
            "SOH data fetched for project %s, unique_vehicles=%s, raw_records=%s",
            selected_project,
            len(vehicles_dict),
            len(raw_data),
        )

        if not vehicles_dict:
            cache.set(cache_key, context, OVERVIEW_CACHE_TTL_SECONDS)
            return render(request, 'battery/battery_health_overview.html', context)

        # ------------------------------------------------------------------ #
        #  Process each vehicle's latest record                               #
        # ------------------------------------------------------------------ #
        context['total_vehicles'] = len(vehicles_dict)

        healthy_count = 0
        warning_count = 0
        critical_count = 0

        battery_details = []
        scatter_plot_data = []

        for reg_num, vehicle in vehicles_dict.items():
            soh = _normalize_soh(vehicle.get('soh', 0))
            api_health_status = vehicle.get('health_status', 'unknown')

            if use_new_api:
                try:
                    odometer = float(vehicle.get('odometer', 0) or 0)
                except (TypeError, ValueError):
                    odometer = 0.0
            else:
                odometer = distance_dict.get(reg_num, 0)

            if use_new_api:
                formatted_date = _format_date(vehicle.get('dt', ''))
            else:
                formatted_date = _format_datetime(vehicle.get('snapshot_datetime', ''))

            status_class, status_color, health_status = _classify_status(soh, api_health_status)

            if status_class == 'healthy':
                healthy_count += 1
            elif status_class == 'warning':
                warning_count += 1
            else:
                critical_count += 1

            battery_details.append({
                'registration_number': reg_num,
                'vendor': vehicle.get('vendor', 'N/A'),
                'spv': vehicle.get('spv', 'N/A'),
                'odometer': round(float(odometer), 2) if float(odometer) > 0 else None,
                'soh': soh,
                'health_status': health_status,
                'status_class': status_class,
                'status_color': status_color,
                'snapshot_datetime': formatted_date,
                'charge_cycles': 'N/A',
                'current_soc': 'N/A',
                'temperature': 'N/A',
            })

            if soh > 0:
                scatter_plot_data.append({
                    'registration_number': reg_num,
                    'soh': float(soh),
                    'odometer': round(float(odometer), 2),
                    'status_color': status_color,
                })

        context['healthy_count'] = healthy_count
        context['warning_count'] = warning_count
        context['critical_count'] = critical_count
        context['battery_data'] = sorted(battery_details, key=lambda x: x['soh'], reverse=False)

        scatter_plot_data_sorted = sorted(scatter_plot_data, key=lambda x: x['soh'], reverse=False)
        context['scatter_data'] = scatter_plot_data_sorted
        context['scatter_data_json'] = json.dumps(scatter_plot_data_sorted)

        if scatter_plot_data_sorted:
            min_soh = min(item['soh'] for item in scatter_plot_data_sorted)
            scatter_y_min = max(0, round(min_soh - 1, 1))
        else:
            scatter_y_min = 0

        context['scatter_y_min'] = scatter_y_min
        context['scatter_y_max'] = 100

        if battery_details:
            total_soh = sum(vehicle['soh'] for vehicle in battery_details)
            context['avg_fleet_soh'] = round(total_soh / len(battery_details), 1)
        else:
            context['avg_fleet_soh'] = 0

        context['health_distribution'] = {
            'healthy': healthy_count,
            'warning': warning_count,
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
                    date_key = snapshot_dt.date().strftime('%Y-%m-%d')

                soh_value = record.get('soh', 0)
                if soh_value:
                    daily_soh[date_key].append(float(soh_value))
            except (ValueError, TypeError) as e:
                logger.warning(f"Error parsing date for trend: {e}")
                continue

        trend_data = []
        for date_key in sorted(daily_soh.keys()):
            soh_values = daily_soh[date_key]
            avg_soh = sum(soh_values) / len(soh_values) if soh_values else 0
            trend_data.append({
                'date': date_key,
                'avg_soh': round(avg_soh, 2),
                'vehicle_count': len(soh_values),
            })

        context['trend_data'] = trend_data
        context['trend_labels'] = [item['date'] for item in trend_data]
        context['trend_values'] = [item['avg_soh'] for item in trend_data]

        # 7-day moving average over the daily SOH data
        moving_avg_data = _compute_moving_average(daily_soh, window=7)
        context['moving_average_data'] = moving_avg_data
        context['moving_average_json'] = json.dumps(moving_avg_data)

        # ------------------------------------------------------------------ #
        #  Outlier Detection: vehicles outside mean ± 2 std dev of SOH        #
        # ------------------------------------------------------------------ #
        outlier_stats = _compute_soh_outliers(scatter_plot_data_sorted)
        if outlier_stats:
            context['outlier_stats'] = outlier_stats
            context['outlier_stats_json'] = json.dumps(outlier_stats)
        else:
            context['outlier_stats'] = None
            context['outlier_stats_json'] = 'null'

    except Exception as e:
        error_msg = f"Error fetching vehicle SOH data: {str(e)}"
        logger.error(error_msg)
        context['error_message'] = error_msg

    cache.set(cache_key, context, OVERVIEW_CACHE_TTL_SECONDS)

    return render(request, 'battery/battery_health_overview.html', context)