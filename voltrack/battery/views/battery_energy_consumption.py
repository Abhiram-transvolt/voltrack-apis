from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.urls import reverse
from datetime import datetime, timedelta, date
import requests
import logging
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from dashboard.project_routing import build_project_prefixed_path

logger = logging.getLogger(__name__)

# API Configuration
VOLTRACK_API_BASE_URL = settings.VOLTRACK_API_BASE_URL
PROCESSED_API_TOKEN = settings.PROCESSED_API_TOKEN


@login_required
def battery_energy_consumption(request):
    """
    View for displaying battery energy consumption dashboard.
    Shows energy usage trends and efficiency metrics from Processed API.
    Uses selected_project from session (set by context processor).
    """
    # Get selected project from session (set by context processor)
    selected_project = request.session.get('selected_project', 'ULTRATECH')
    
    vehicle_dashboard_url = build_project_prefixed_path(
        reverse('dashboard:vehicle_dashboard'), selected_project
    )
    context = {
        'title': 'Battery Energy Consumption',
        'energy_data': None,
        'errors': [],
        'selected_project': selected_project,
        'vehicle_dashboard_url': vehicle_dashboard_url,
    }

    
    # Get parameters from request and always fetch data (including first load)
    try:
        # Parse parameters
        if request.method == 'POST':
            start_date_str = request.POST.get('start_date')
            end_date_str = request.POST.get('end_date')
            vehicle_search = request.POST.get('vehicle_search', '').strip()
        else:
            start_date_str = request.GET.get('start_date')
            end_date_str = request.GET.get('end_date')
            vehicle_search = request.GET.get('vehicle_search', '').strip()
            
        # Validate and parse dates
        DarkTheme=request.session.get('theme') == 'dark'
        context['dark_theme'] = DarkTheme
        if not start_date_str or not end_date_str:
            yesterday = date.today() - timedelta(days=1)
            start_date = yesterday
            end_date = yesterday
        else:
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                yesterday = date.today() - timedelta(days=1)
                start_date = yesterday
                end_date = yesterday
                context['errors'].append('Invalid date format. Using yesterday.')
            
        context['start_date'] = start_date
        context['end_date'] = end_date
        context['vehicle_search'] = vehicle_search
        context['selected_vehicle'] = vehicle_search if vehicle_search else None
        
        logger.info(f"Fetching energy consumption data: Project={selected_project}, dates={start_date} to {end_date}")
        
        # Fetch energy efficiency data using selected project
        energy_data = _fetch_energy_efficiency_data(selected_project, start_date, end_date)
        # print(f"Fetched energy data: {energy_data}")  # Debug log
            
        if energy_data and 'data' in energy_data:
            vehicles_data = energy_data.get('data', [])
            context['energy_data'] = energy_data
                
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
                        # Flag records below quality threshold (shown in orange, excluded from stats)
                        is_excluded = float(vehicle.get('distance_km', 0)) < 10 or float(vehicle.get('total_discharge_pct', 0)) < 10
                        dt_value = vehicle.get('dt', '')
                        record = {
                            'registration_number': vehicle.get('registration_number', 'Unknown'),
                            # API provides `dt` (YYYY-MM-DD). Keep both `dt` and `date` for template/JS compatibility.
                            'dt': dt_value,
                            'date': dt_value,
                            'energy_consumed_kwh': round(float(vehicle.get('energy_consumed_kwh', 0)), 2),
                            'energy_idle_kwh': round(float(vehicle.get('energy_idle_kwh', 0)), 2),
                            'energy_moving_kwh': round(float(vehicle.get('energy_moving_kwh', 0)), 2),
                            'energy_efficiency_kwh_per_km': round(float(vehicle.get('efficiency_kwh_per_km', 0)), 2),
                            'distance_km': round(float(vehicle.get('distance_km', 0)), 2),
                            'total_discharge_percent': round(float(vehicle.get('total_discharge_pct', 0)), 2),
                            'is_excluded': is_excluded,
                            'is_outlier': False,
                        }
                        individual_records.append(record)
                    
                    # Sort by date (most recent first)
                    sorted_vehicles = sorted(individual_records, key=lambda x: x.get('date', ''), reverse=True)

                    # Outlier detection (2 std devs) on included records
                    included_eff = [v['energy_efficiency_kwh_per_km'] for v in sorted_vehicles if not v['is_excluded']]
                    if len(included_eff) >= 2:
                        import math
                        eff_mean = sum(included_eff) / len(included_eff)
                        eff_std = math.sqrt(sum((x - eff_mean) ** 2 for x in included_eff) / len(included_eff))
                        outlier_low = round(eff_mean - 2 * eff_std, 2)
                        outlier_high = round(eff_mean + 2 * eff_std, 2)
                        for v in sorted_vehicles:
                            if not v['is_excluded']:
                                v['is_outlier'] = not (outlier_low <= v['energy_efficiency_kwh_per_km'] <= outlier_high)
                        context['outlier_low'] = outlier_low
                        context['outlier_high'] = outlier_high

                    context['vehicles'] = sorted_vehicles
                    context['showing_daily_records'] = True

                    # Calculate summary only from included (non-excluded, non-outlier) records
                    included_records = [v for v in sorted_vehicles if not v['is_excluded'] and not v['is_outlier']]
                    total_energy_kwh = sum(float(v.get('energy_consumed_kwh', 0)) for v in included_records)
                    avg_efficiency = sum(float(v.get('energy_efficiency_kwh_per_km', 0)) for v in included_records) / len(included_records) if included_records else 0
                    total_vehicles = 1  # Selected vehicle count
                    
                    context['summary'] = {
                        'total_vehicles': total_vehicles,
                        'total_energy_kwh': round(total_energy_kwh, 2),
                        'avg_efficiency': round(avg_efficiency, 2),
                    }
                    
                    # Chart data: outliers purple, excluded orange, normal blue
                    if sorted_vehicles:
                        chart_labels = [v.get('date', 'Unknown') for v in sorted_vehicles]
                        efficiency_values = [float(v['energy_efficiency_kwh_per_km']) for v in sorted_vehicles]
                        chart_colors = [
                            'rgba(239, 68, 68, 0.7)' if v['is_outlier']
                            else 'rgba(249, 115, 22, 0.7)' if v['is_excluded']
                            else 'rgba(59, 130, 246, 0.7)'
                            for v in sorted_vehicles
                        ]
                        context['chart_labels'] = chart_labels
                        context['chart_data'] = efficiency_values
                        context['chart_colors'] = chart_colors
                        context['chart_type'] = 'daily_records'
                        context['chart_idle_data'] = [float(v.get('energy_idle_kwh', 0)) for v in sorted_vehicles]
                        context['chart_moving_data'] = [float(v.get('energy_moving_kwh', 0)) for v in sorted_vehicles]
                    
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
                                'energy_consumed_kwh': 0,
                                'energy_idle_kwh': 0,
                                'energy_moving_kwh': 0,
                                'energy_efficiency_kwh_per_km_sum': 0,
                                'distance_km': 0,
                                'total_discharge_percent': 0,
                                'record_count': 0,
                                'valid_efficiency_count': 0,
                            }
                        else:
                            # Keep the latest date (YYYY-MM-DD compares lexicographically)
                            if dt_value and (not vehicle_aggregates[reg_number].get('dt') or dt_value > vehicle_aggregates[reg_number]['dt']):
                                vehicle_aggregates[reg_number]['dt'] = dt_value
                        
                        daily_dist = float(vehicle.get('distance_km', 0))
                        daily_discharge = float(vehicle.get('total_discharge_pct', 0))

                        # Sum metrics across multiple days for this vehicle
                        vehicle_aggregates[reg_number]['energy_consumed_kwh'] += float(vehicle.get('energy_consumed_kwh', 0))
                        vehicle_aggregates[reg_number]['energy_idle_kwh'] += float(vehicle.get('energy_idle_kwh', 0))
                        vehicle_aggregates[reg_number]['energy_moving_kwh'] += float(vehicle.get('energy_moving_kwh', 0))
                        vehicle_aggregates[reg_number]['distance_km'] += daily_dist
                        vehicle_aggregates[reg_number]['total_discharge_percent'] += daily_discharge
                        vehicle_aggregates[reg_number]['record_count'] += 1
                        # Only average efficiency from valid daily records to prevent short/low-quality trips
                        # from inflating the average (e.g. 0.5 km trip → 10+ kwh/km)
                        if daily_dist >= 10 and daily_discharge >= 10:
                            vehicle_aggregates[reg_number]['energy_efficiency_kwh_per_km_sum'] += float(vehicle.get('efficiency_kwh_per_km', 0))
                            vehicle_aggregates[reg_number]['valid_efficiency_count'] += 1
                    
                    # Convert aggregated data; flag below-threshold vehicles (shown in orange, excluded from stats)
                    aggregated_vehicles = []
                    for reg_number, data in vehicle_aggregates.items():
                        valid_count = data['valid_efficiency_count']
                        avg_efficiency = data['energy_efficiency_kwh_per_km_sum'] / valid_count if valid_count > 0 else 0
                        avg_discharge = data['total_discharge_percent'] / data['record_count'] if data['record_count'] > 0 else 0
                        total_dist = data['distance_km']
                        # Exclude vehicles that have no valid records (all trips were too short/low-charge)
                        is_excluded = valid_count == 0
                        aggregated_vehicles.append({
                            'registration_number': data['registration_number'],
                            'dt': data.get('dt', ''),
                            'date': data.get('dt', ''),
                            'energy_consumed_kwh': round(data['energy_consumed_kwh'], 2),
                            'energy_idle_kwh': round(data['energy_idle_kwh'], 2),
                            'energy_moving_kwh': round(data['energy_moving_kwh'], 2),
                            'energy_efficiency_kwh_per_km': round(avg_efficiency, 2),
                            'distance_km': round(total_dist, 2),
                            'total_discharge_percent': round(avg_discharge, 2),
                            'is_excluded': is_excluded,
                            'is_outlier': False,
                        })
                    
                    # Calculate metrics from aggregated vehicles
                    if aggregated_vehicles:
                        # Sort: included vehicles by efficiency desc, excluded vehicles at end
                        sorted_vehicles = sorted(aggregated_vehicles, key=lambda x: (x['is_excluded'], -float(x['energy_efficiency_kwh_per_km'])))
                        
                        # Outlier detection (2 std devs) on included vehicles
                        included_agg = [v for v in sorted_vehicles if not v['is_excluded']]
                        included_eff = [float(v['energy_efficiency_kwh_per_km']) for v in included_agg]
                        if len(included_eff) >= 2:
                            import math
                            eff_mean = sum(included_eff) / len(included_eff)
                            eff_std = math.sqrt(sum((x - eff_mean) ** 2 for x in included_eff) / len(included_eff))
                            outlier_low = round(eff_mean - 2 * eff_std, 2)
                            outlier_high = round(eff_mean + 2 * eff_std, 2)
                            for v in sorted_vehicles:
                                if not v['is_excluded']:
                                    v['is_outlier'] = not (outlier_low <= float(v['energy_efficiency_kwh_per_km']) <= outlier_high)
                            context['outlier_low'] = outlier_low
                            context['outlier_high'] = outlier_high

                        context['vehicles'] = sorted_vehicles

                        # Summaries only from non-excluded, non-outlier vehicles; total_vehicles counts all
                        included_agg = [v for v in sorted_vehicles if not v['is_excluded'] and not v['is_outlier']]
                        total_energy_kwh = sum(float(v['energy_consumed_kwh']) for v in included_agg)
                        total_vehicles = len(sorted_vehicles)
                        avg_efficiency = sum(float(v['energy_efficiency_kwh_per_km']) for v in included_agg) / len(included_agg) if included_agg else 0
                        
                        context['summary'] = {
                            'total_vehicles': total_vehicles,
                            'total_energy_kwh': round(total_energy_kwh, 2),
                            'avg_efficiency': round(avg_efficiency, 2),
                        }
                        
                        # Chart data — outliers purple, excluded orange, normal blue
                        vehicle_labels = [v['registration_number'] for v in sorted_vehicles]
                        efficiency_values = [float(v['energy_efficiency_kwh_per_km']) for v in sorted_vehicles]
                        chart_colors = [
                            'rgba(239, 68, 68, 0.7)' if v['is_outlier']
                            else 'rgba(249, 115, 22, 0.7)' if v['is_excluded']
                            else 'rgba(59, 130, 246, 0.7)'
                            for v in sorted_vehicles
                        ]
                        context['chart_labels'] = vehicle_labels
                        context['chart_data'] = efficiency_values
                        context['chart_colors'] = chart_colors
                        context['chart_type'] = 'single_vendor'
                        context['chart_idle_data'] = [float(v.get('energy_idle_kwh', 0)) for v in sorted_vehicles]
                        context['chart_moving_data'] = [float(v.get('energy_moving_kwh', 0)) for v in sorted_vehicles]
                    else:
                        context['errors'].append('No vehicle data found for the selected date range and project.')
        else:
            context['errors'].append('Unable to fetch energy consumption data.')
    except Exception as e:
        logger.error(f"Error in battery_energy_consumption view: {e}")
        context['errors'].append(f"Error fetching data: {str(e)}")

    
    return render(request, 'battery/battery_energy_consumption.html', context)


def _fetch_energy_efficiency_data(project: str, start_date: date, end_date: date) -> dict:
    """
    Fetch energy efficiency data from Processed API for all vendors of the project.
    Handles pagination and multiple vendors dynamically.
    
    Args:
        project: Project name from selected_project (MBMT, UMT, ULTRATECH, etc.)
        start_date: Start date for query
        end_date: End date for query
        
    Returns:
        Dictionary with combined energy efficiency data from all vendors or None if error
    """
    try:
        # Look up vendors for this specific project from the SPV-vendor mapping
        vendors = VENDOR_SPV_LIST.get(project, getattr(settings, 'COMMON_VENDORS', ['intangles']))
        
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
        
        # Fetch data for each vendor
        for vendor in vendors:
            logger.info(f"Fetching data for project {project}, vendor {vendor}")
            
            # Build query parameters for this vendor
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
                # Continue with other vendors even if one fails
                continue
        
        # Combine all vendor data
        combined_data = {
            'data': all_vendor_data,
            'total': total_records,
            'vendors_fetched': vendors
        }
        
        logger.info(f"Successfully fetched energy efficiency data: {total_records} total records from vendors: {vendors}")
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
        logger.error(f"Error fetching energy efficiency data for project {project}: {e}")
        return None


@login_required
def battery_energy_consumption_api(request):
    """
    API endpoint for fetching energy consumption data (for AJAX requests).
    Uses selected_project from session (set by context processor).
    """
    try:
        # Get selected project from session (set by context processor)
        selected_project = request.session.get('selected_project', 'ULTRATECH')
        
        start_date_str = request.GET.get('start_date')
        end_date_str = request.GET.get('end_date')
        
        if not start_date_str or not end_date_str:
            return JsonResponse({'error': 'Missing date parameters'}, status=400)
        
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        energy_data = _fetch_energy_efficiency_data(selected_project, start_date, end_date)
        
        if not energy_data:
            return JsonResponse({'error': 'Unable to fetch data'}, status=500)
        
        
        return JsonResponse({
            'status': 'success',
            'data': energy_data.get('data', []),
            'summary': energy_data.get('summary', {}),
            'total_records': len(energy_data.get('data', []))
        })
        
    except Exception as e:
        logger.error(f"Error in API endpoint: {e}")
        return JsonResponse({'error': str(e)}, status=500)