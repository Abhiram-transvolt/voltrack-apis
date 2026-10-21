from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.urls import reverse
from datetime import datetime, timedelta, date
import requests
import logging
import os
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from vehicle.vendor_spv_list import SPV_VENDOR_MAP
from dashboard.project_routing import build_project_prefixed_path


logger = logging.getLogger(__name__)

# API Configuration
VOLTRACK_API_BASE_URL = settings.VOLTRACK_API_BASE_URL
PROCESSED_API_TOKEN = settings.PROCESSED_API_TOKEN


def _default_fleet_mileage_date_range(today: date | None = None) -> tuple[date, date]:
    """Default range for initial load: yesterday → yesterday."""
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    return yesterday, yesterday


@login_required
def battery_fleet_mileage(request):
    """
    View for displaying fleet mileage dashboard.
    Shows distance travelled and efficiency metrics across the fleet.
    Supports multiple date range selection with distance summation.
    Uses selected_project from session (set by context processor).
    """
    # Get selected project from session (set by context processor)
    selected_project = request.session.get('selected_project', 'ULTRATECH')
    
    vehicle_dashboard_url = build_project_prefixed_path(
        reverse('dashboard:vehicle_dashboard'), selected_project
    )
    context = {
        'title': 'Fleet Mileage',
        'mileage_data': None,
        'errors': [],
        'selected_project': selected_project,
        'vehicle_dashboard_url': vehicle_dashboard_url,
    }
    
    try:
        # Parse parameters (GET is default for dashboard filters)
        params = request.POST if request.method == 'POST' else request.GET
        start_date_str = params.get('start_date')
        end_date_str = params.get('end_date')
        vehicle_search = (params.get('vehicle_search') or '').strip()

        # Validate and parse dates
        if not start_date_str or not end_date_str:
            start_date, end_date = _default_fleet_mileage_date_range()
        else:
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                start_date, end_date = _default_fleet_mileage_date_range()
                context['errors'].append('Invalid date format. Using Feb 1 to today.')

        context['start_date'] = start_date
        context['end_date'] = end_date
        context['vehicle_search'] = vehicle_search
        context['selected_vehicle'] = vehicle_search if vehicle_search else None

        logger.info(f"Fetching fleet mileage data: Project={selected_project}, dates={start_date} to {end_date}")

        # Fetch mileage data using selected project
        mileage_data = _fetch_fleet_mileage_data(selected_project, start_date, end_date)

        # Build odometer lookup: {(registration_number, dt): {start_odometer, end_odometer}}
        odometer_lookup = {}
        try:
            _mileage_reg_numbers = {v.get('registration_number') for v in mileage_data.get('data', [])} if mileage_data else None
            odometer_data = _fetch_odometer_data(selected_project, start_date, end_date, reg_numbers=_mileage_reg_numbers)
            for row in odometer_data:
                key = (row.get('registration_number'), row.get('dt'))
                odometer_lookup[key] = {
                    'start_odometer': row.get('start_odometer'),
                    'end_odometer': row.get('end_odometer'),
                }
        except Exception as e:
            logger.warning(f"Could not fetch odometer data: {e}")

        if mileage_data and 'data' in mileage_data:
            vehicles_data = mileage_data.get('data', [])
            context['mileage_data'] = mileage_data

            # Filter by vehicle search if specified
            if vehicle_search:
                filtered_by_search = [
                    v for v in vehicles_data
                    if vehicle_search.lower() in v.get('registration_number', '').lower()
                ]
            else:
                filtered_by_search = vehicles_data

            # Data processing logic: aggregate vs daily records
            if vehicle_search:
                # Vehicle selected - show individual daily records with dates
                individual_records = []
                for vehicle in filtered_by_search:
                    dt_value = vehicle.get('dt', '')
                    # Flag records below quality threshold (shown in red, excluded from stats)
                    is_excluded = float(vehicle.get('distance_km', 0)) < 10 or float(vehicle.get('total_discharge_pct', 0)) < 10
                    odo = odometer_lookup.get((vehicle.get('registration_number'), dt_value), {})
                    record = {
                        'registration_number': vehicle.get('registration_number', 'Unknown'),
                        'dt': dt_value,
                        'date': dt_value,
                        'distance_km': round(float(vehicle.get('distance_km', 0)), 2),
                        'energy_consumed_kwh': round(float(vehicle.get('energy_consumed_kwh', 0)), 2),
                        'total_discharge_percent': round(float(vehicle.get('total_discharge_pct', 0)), 2),
                        'start_odometer': odo.get('start_odometer'),
                        'end_odometer': odo.get('end_odometer'),
                        'is_excluded': is_excluded,
                    }
                    individual_records.append(record)

                # Sort by date (most recent first)
                sorted_vehicles = sorted(individual_records, key=lambda x: x.get('date', ''), reverse=True)
                context['vehicles'] = sorted_vehicles
                context['showing_daily_records'] = True

                # Calculate summary only from included (non-excluded) records
                included_records = [v for v in filtered_by_search if float(v.get('distance_km', 0)) >= 10 and float(v.get('total_discharge_pct', 0)) >= 10]
                total_distance_km = sum(float(v.get('distance_km', 0)) for v in included_records)
                total_energy_kwh = sum(float(v.get('energy_consumed_kwh', 0)) for v in included_records)
                avg_distance = total_distance_km / len(included_records) if included_records else 0
                total_vehicles = 1  # Selected vehicle count

                context['summary'] = {
                    'total_vehicles': total_vehicles,
                    'total_distance_km': round(total_distance_km, 2),
                    'avg_distance': round(avg_distance, 2),
                }

                # Chart data for daily records — excluded records shown as red bars
                if sorted_vehicles:
                    chart_labels = [v.get('date', 'Unknown') for v in sorted_vehicles]
                    distance_values = [float(v['distance_km']) for v in sorted_vehicles]
                    chart_colors = ['rgba(249, 115, 22, 0.7)' if v['is_excluded'] else 'rgba(59, 130, 246, 0.7)' for v in sorted_vehicles]

                    context['chart_labels'] = chart_labels
                    context['chart_data'] = distance_values
                    context['chart_colors'] = chart_colors
                    context['chart_type'] = 'daily_records'

            else:
                # No specific vehicle - show aggregated data by vehicle
                context['showing_daily_records'] = False

                vehicle_aggregates = {}
                for vehicle in filtered_by_search:
                    reg_number = vehicle.get('registration_number', 'Unknown')
                    dt_value = vehicle.get('dt', '')

                    if reg_number not in vehicle_aggregates:
                        vehicle_aggregates[reg_number] = {
                            'registration_number': reg_number,
                            'dt': dt_value,
                            'earliest_dt': dt_value,
                            'distance_km': 0,
                            'energy_consumed_kwh': 0,
                            'total_discharge_percent': 0,
                            'record_count': 0,
                            'valid_distance_km': 0,
                            'valid_record_count': 0,
                            'start_odometer': None,
                            'end_odometer': None,
                        }
                        odo = odometer_lookup.get((reg_number, dt_value), {})
                        vehicle_aggregates[reg_number]['start_odometer'] = odo.get('start_odometer')
                        vehicle_aggregates[reg_number]['end_odometer'] = odo.get('end_odometer')
                    else:
                        # Keep latest date for end_odometer, earliest date for start_odometer
                        if dt_value and (not vehicle_aggregates[reg_number].get('dt') or dt_value > vehicle_aggregates[reg_number]['dt']):
                            vehicle_aggregates[reg_number]['dt'] = dt_value
                            odo = odometer_lookup.get((reg_number, dt_value), {})
                            if odo.get('end_odometer') is not None:
                                vehicle_aggregates[reg_number]['end_odometer'] = odo.get('end_odometer')
                        if dt_value and dt_value < vehicle_aggregates[reg_number].get('earliest_dt', dt_value):
                            vehicle_aggregates[reg_number]['earliest_dt'] = dt_value
                            odo = odometer_lookup.get((reg_number, dt_value), {})
                            if odo.get('start_odometer') is not None:
                                vehicle_aggregates[reg_number]['start_odometer'] = odo.get('start_odometer')

                    daily_dist = float(vehicle.get('distance_km', 0))
                    daily_discharge = float(vehicle.get('total_discharge_pct', 0))

                    vehicle_aggregates[reg_number]['distance_km'] += daily_dist
                    vehicle_aggregates[reg_number]['energy_consumed_kwh'] += float(vehicle.get('energy_consumed_kwh', 0))
                    vehicle_aggregates[reg_number]['total_discharge_percent'] += daily_discharge
                    vehicle_aggregates[reg_number]['record_count'] += 1
                    # Track valid days separately for avg daily distance calculation
                    if daily_dist >= 10 and daily_discharge >= 10:
                        vehicle_aggregates[reg_number]['valid_distance_km'] += daily_dist
                        vehicle_aggregates[reg_number]['valid_record_count'] += 1

                # Convert aggregated data; flag below-threshold vehicles (shown in red, excluded from stats)
                aggregated_vehicles = []
                for reg_number, data in vehicle_aggregates.items():
                    avg_discharge = data['total_discharge_percent'] / data['record_count'] if data['record_count'] > 0 else 0
                    total_dist = data['distance_km']
                    valid_count = data['valid_record_count']
                    valid_dist = data['valid_distance_km']
                    # Exclude vehicles that have no valid records (all trips were too short/low-charge)
                    is_excluded = valid_count == 0
                    # Avg daily distance from valid records only
                    avg_daily_dist = valid_dist / valid_count if valid_count > 0 else 0
                    aggregated_vehicles.append({
                        'registration_number': data['registration_number'],
                        'dt': data.get('dt', ''),
                        'date': data.get('dt', ''),
                        'distance_km': round(total_dist, 2),
                        'avg_daily_distance_km': round(avg_daily_dist, 2),
                        'energy_consumed_kwh': round(data['energy_consumed_kwh'], 2),
                        'total_discharge_percent': round(avg_discharge, 2),
                        'start_odometer': data.get('start_odometer'),
                        'end_odometer': data.get('end_odometer'),
                        'valid_record_count': valid_count,
                        'is_excluded': is_excluded,
                    })

                # Calculate metrics from aggregated vehicles
                if aggregated_vehicles:
                    # Sort: included vehicles by distance desc, excluded vehicles at end
                    sorted_vehicles = sorted(aggregated_vehicles, key=lambda x: (x['is_excluded'], -float(x['distance_km'])))
                    context['vehicles'] = sorted_vehicles

                    # Summaries only from non-excluded vehicles; total_vehicles counts all
                    included_agg = [v for v in sorted_vehicles if not v['is_excluded']]
                    total_distance_km = sum(float(v['distance_km']) for v in included_agg)
                    total_vehicles = len(sorted_vehicles)
                    # avg_distance = avg daily distance per vehicle (not total per vehicle)
                    total_valid_days = sum(v.get('valid_record_count', 1) for v in included_agg)
                    avg_distance = total_distance_km / total_valid_days if total_valid_days > 0 else 0

                    context['summary'] = {
                        'total_vehicles': total_vehicles,
                        'total_distance_km': round(total_distance_km, 2),
                        'avg_distance': round(avg_distance, 2),
                    }

                    # Chart data — all vehicles, excluded ones shown as orange bars
                    vehicle_labels = [v['registration_number'] for v in sorted_vehicles]
                    distance_values = [float(v['distance_km']) for v in sorted_vehicles]
                    chart_colors = ['rgba(249, 115, 22, 0.7)' if v['is_excluded'] else 'rgba(59, 130, 246, 0.7)' for v in sorted_vehicles]

                    context['chart_labels'] = vehicle_labels
                    context['chart_data'] = distance_values
                    context['chart_colors'] = chart_colors
                    context['chart_type'] = 'single_vendor'
                else:
                    context['errors'].append('No vehicle data found for the selected date range and project.')
        else:
            context['errors'].append('Unable to fetch fleet mileage data.')

    except Exception as e:
        logger.error(f"Error in battery_fleet_mileage view: {e}")
        context['errors'].append(f"Error fetching data: {str(e)}")
    
    return render(request, 'battery/battery_fleet_mileage.html', context)


def _fetch_fleet_mileage_data(project: str, start_date: date, end_date: date) -> dict:
    """
    Fetch fleet mileage data from Processed API for the project.
    Uses SPV_VENDOR_MAP to determine the correct vendor for the project.
    
    Args:
        project: Project name from selected_project (MBMT, UMT, ULTRATECH, etc.)
        start_date: Start date for query
        end_date: End date for query
        
    Returns:
        Dictionary with combined mileage data or None if error
    """
    try:
        # Get vendor for this project from mapping (ULTRATECH always uses 'intangles')
        vendor = SPV_VENDOR_MAP.get(project, 'intangles')
        
        # Build API URL
        url = f"{VOLTRACK_API_BASE_URL}/analytics/soc-discharge"
        
        # Format dates as YYYY-MM-DD
        start_str = start_date.strftime('%Y-%m-%d') if isinstance(start_date, date) else str(start_date)
        end_str = end_date.strftime('%Y-%m-%d') if isinstance(end_date, date) else str(end_date)
        
        # Add authorization header if token is available
        headers = {}
        if PROCESSED_API_TOKEN:
            headers['x-api-key'] = PROCESSED_API_TOKEN
        
        all_vendor_data = []
        total_records = 0
        
        # Fetch data for the project vendor
        logger.info(f"Fetching data for project {project}, vendor {vendor}")
        
        # Build query parameters
        initial_params = {
            'start_date': start_str,
            'end_date': end_str,
            'spv': project,
            'vendor': vendor,
            'limit':1500
        }
        
        try:
            # Step 1: Fetch first page
            initial_response = requests.get(
                url,
                params=initial_params,
                headers=headers,
                timeout=30
            )
            initial_response.raise_for_status()
            initial_data = initial_response.json()
            
            # Start with first page data
            vendor_data = initial_data.get('data', [])
            next_cursor = initial_data.get('pagination', {}).get('next_cursor')
            
            # Step 2: Follow cursor-based pagination
            while next_cursor:
                cursor_params = {**initial_params, 'cursor': next_cursor}
                
                try:
                    page_response = requests.get(
                        url,
                        params=cursor_params,
                        headers=headers,
                        timeout=30
                    )
                    page_response.raise_for_status()
                    page_data = page_response.json()
                    vendor_data.extend(page_data.get('data', []))
                    next_cursor = page_data.get('pagination', {}).get('next_cursor')
                    
                    logger.info(f"Vendor {vendor}: Fetched cursor page: {len(page_data.get('data', []))} records")
                    
                except Exception as e:
                    logger.error(f"Error fetching cursor page for vendor {vendor}: {e}")
                    break
            
            # Add vendor data to combined results
            all_vendor_data.extend(vendor_data)
            total_records += len(vendor_data)
            
            logger.info(f"Vendor {vendor}: Successfully fetched {len(vendor_data)} records")
            
        except Exception as e:
            logger.error(f"Error fetching data for vendor {vendor}: {e}")
        
        # Return combined data
        combined_data = {
            'data': all_vendor_data,
            'total': total_records,
            'vendor_fetched': vendor
        }
        
        logger.info(f"Successfully fetched mileage data: {total_records} total records from vendor: {vendor}")
        return combined_data
        
    except requests.exceptions.Timeout:
        logger.error(f"Processed API request timed out for project {project}")
        return None
    except requests.exceptions.ConnectionError:
        logger.error(f"Failed to connect to Processed API for project {project}")
        return None
    except requests.exceptions.HTTPError as e:
        logger.error(f"Processed API error {e.response.status_code} for project {project}: {e.response.text}")
        return None
    except Exception as e:
        logger.error(f"Error fetching mileage data for project {project}: {e}")
        return None


def _fetch_odometer_data(project: str, start_date: date, end_date: date, reg_numbers: set = None) -> list:
    """
    Fetch start/end odometer readings from daily_distance_baseline endpoint.
    Scoped to spv/vendor (same as _fetch_fleet_mileage_data) so registration_number
    stays a safe join key with soc-discharge data — the same registration_number
    can belong to different vehicles under different vendors/projects.
    Returns a flat list of records with registration_number, dt, start_odometer, end_odometer.
    """
    vendor = SPV_VENDOR_MAP.get(project, 'intangles')
    url = f"{VOLTRACK_API_BASE_URL}/analytics/daily-distance-baseline"
    start_str = start_date.strftime('%Y-%m-%d') if isinstance(start_date, date) else str(start_date)
    end_str = end_date.strftime('%Y-%m-%d') if isinstance(end_date, date) else str(end_date)
    headers = {'x-api-key': PROCESSED_API_TOKEN} if PROCESSED_API_TOKEN else {}
    params = {
        'start_date': start_str,
        'end_date': end_str,
        'spv': project,
        'vendor': vendor,
        'limit': 1000,  # API max is 1000 (422 above that); pagination below fetches the rest
    }

    response = requests.get(url, params=params, headers=headers, timeout=30)
    response.raise_for_status()
    data = response.json()
    rows = data.get('data', [])
    next_cursor = data.get('pagination', {}).get('next_cursor')

    while next_cursor:
        page_response = requests.get(
            url, params={**params, 'cursor': next_cursor}, headers=headers, timeout=30
        )
        page_response.raise_for_status()
        page_data = page_response.json()
        rows.extend(page_data.get('data', []))
        next_cursor = page_data.get('pagination', {}).get('next_cursor')

    if reg_numbers:
        rows = [r for r in rows if r.get('registration_number') in reg_numbers]
    return rows