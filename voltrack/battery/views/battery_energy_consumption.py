from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from datetime import datetime, timedelta, date
import requests
import logging
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST

logger = logging.getLogger(__name__)

# Processed API Configuration
PROCESSED_API_BASE_URL = settings.PROCESSED_API_BASE_URL
PROCESSED_API_TOKEN = settings.PROCESSED_API_TOKEN

# Dynamic vendor display names - completely configurable
def get_vendor_display_name(vendor):
    """Get short display name for vendor - fully dynamic, no hardcoding"""
    if not vendor:
        return 'UK'  # Unknown
    
    # Check Django settings first for custom mappings
    vendor_display_map = getattr(settings, 'VENDOR_DISPLAY_NAMES', {})
    if vendor in vendor_display_map:
        return vendor_display_map[vendor]
    
    # Fallback: use first 2 uppercase letters of vendor name
    return vendor.upper()[:2] if len(vendor) >= 2 else vendor.upper()


@login_required
def battery_energy_consumption(request):
    """
    View for displaying battery energy consumption dashboard.
    Shows energy usage trends and efficiency metrics from Processed API.
    Uses selected_project from session (set by context processor).
    """
    # Get selected project from session (set by context processor)
    selected_project = request.session.get('selected_project', 'ULTRATECH')
    
    # Get SPV list for the selected project
    project_spv_list = VENDOR_SPV_LIST.get(selected_project, [])
    
    context = {
        'title': 'Battery Energy Consumption',
        'energy_data': None,
        'errors': [],
        'available_vendors': [],
        'selected_vendor': '',
        'selected_project': selected_project
    }
    
    # Get parameters from request
    if request.method == 'POST' or request.GET:
        try:
            # Parse parameters
            if request.method == 'POST':
                start_date_str = request.POST.get('start_date')
                end_date_str = request.POST.get('end_date')
                selected_vendor = request.POST.get('vendor', '').strip()
                vehicle_search = request.POST.get('vehicle_search', '').strip()
            else:
                start_date_str = request.GET.get('start_date')
                end_date_str = request.GET.get('end_date')
                selected_vendor = request.GET.get('vendor', '').strip()
                vehicle_search = request.GET.get('vehicle_search', '').strip()
            
            # Validate and parse dates
            if not start_date_str or not end_date_str:
                end_date = date.today()
                start_date = end_date - timedelta(days=15)
            else:
                try:
                    start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                    end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
                except ValueError:
                    end_date = date.today()
                    start_date = end_date - timedelta(days=15)
                    context['errors'].append('Invalid date format. Using last 15 days.')
            
            context['start_date'] = start_date
            context['end_date'] = end_date
            context['vehicle_search'] = vehicle_search
            context['selected_vehicle'] = vehicle_search if vehicle_search else None
            
            logger.info(f"Fetching energy consumption data: Project={selected_project}, dates={start_date} to {end_date}")
            
            # Fetch energy efficiency data using selected project  
            energy_data = _fetch_energy_efficiency_data(selected_project, start_date, end_date)
            
            if energy_data and 'data' in energy_data:
                vehicles_data = energy_data.get('data', [])
                context['energy_data'] = energy_data
                
                # Detect vendors actually available in the data
                data_vendors = sorted(set(v.get('vendor', '') for v in vehicles_data if v.get('vendor')))
                
                # Only show vendor options if multiple vendors exist in data
                context['available_vendors'] = data_vendors if len(data_vendors) > 1 else []
                context['has_multiple_vendors'] = len(data_vendors) > 1
                context['selected_vendor'] = selected_vendor if selected_vendor in data_vendors else ''
                
                # Create vendor display mapping for template
                vendor_display_map = {}
                for vendor in data_vendors:
                    vendor_display_map[vendor] = get_vendor_display_name(vendor)
                context['vendor_display_map'] = vendor_display_map
                
                # Filter by vendor if specified
                if selected_vendor:
                    filtered_by_vendor = [v for v in vehicles_data if v.get('vendor') == selected_vendor]
                else:
                    filtered_by_vendor = vehicles_data
                
                # Filter by vehicle search if specified
                if vehicle_search:
                    filtered_by_search = [
                        v for v in filtered_by_vendor 
                        if vehicle_search.lower() in v.get('registration_number', '').lower()
                    ]
                else:
                    filtered_by_search = filtered_by_vendor
                
                # Filter vehicles: exclude if distance < 10 km OR total_discharge_percent < 10%
                filtered_vehicles = [
                    v for v in filtered_by_search 
                    if float(v.get('distance_km', 0)) >= 10 and float(v.get('total_discharge_percent', 0)) >= 10
                ]
                
                # Data processing logic: aggregate vs daily records
                if vehicle_search:
                    # Vehicle selected - show individual daily records with dates
                    individual_records = []
                    for vehicle in filtered_vehicles:
                        # Add date field for daily breakdown
                        record = {
                            'registration_number': vehicle.get('registration_number', 'Unknown'),
                            'vendor': vehicle.get('vendor', ''),
                            'vendor_display': get_vendor_display_name(vehicle.get('vendor', '')),
                            'date': vehicle.get('efficiency_date', ''),
                            'energy_consumed_kwh': round(float(vehicle.get('energy_consumed_kwh', 0)), 2),
                            'energy_efficiency_kwh_per_km': round(float(vehicle.get('energy_efficiency_kwh_per_km', 0)), 2),
                            'distance_km': round(float(vehicle.get('distance_km', 0)), 2),
                            'total_discharge_percent': round(float(vehicle.get('total_discharge_percent', 0)), 2)
                        }
                        individual_records.append(record)
                    
                    # Sort by date (most recent first)
                    sorted_vehicles = sorted(individual_records, key=lambda x: x.get('date', ''), reverse=True)
                    context['vehicles'] = sorted_vehicles
                    context['showing_daily_records'] = True
                    
                    # Calculate summary from all filtered records for cards (aggregated values)
                    total_energy_kwh = sum(float(v.get('energy_consumed_kwh', 0)) for v in filtered_vehicles)
                    total_distance_km = sum(float(v.get('distance_km', 0)) for v in filtered_vehicles)
                    avg_efficiency = sum(float(v.get('energy_efficiency_kwh_per_km', 0)) for v in filtered_vehicles) / len(filtered_vehicles) if filtered_vehicles else 0
                    total_vehicles = 1  # Selected vehicle count
                    
                    context['summary'] = {
                        'total_vehicles': total_vehicles,
                        'total_energy_kwh': round(total_energy_kwh, 2),
                        'avg_efficiency': round(avg_efficiency, 2),
                    }
                    
                    # Chart data for daily records (date-wise)
                    if sorted_vehicles:
                        chart_labels = [v.get('date', 'Unknown') for v in sorted_vehicles]
                        efficiency_values = [float(v['energy_efficiency_kwh_per_km']) for v in sorted_vehicles]
                        chart_colors = ['rgba(59, 130, 246, 0.8)'] * len(chart_labels)
                        
                        context['chart_labels'] = chart_labels
                        context['chart_data'] = efficiency_values
                        context['chart_colors'] = chart_colors
                        context['chart_type'] = 'daily_records'
                        context['intangles_data'] = []
                        context['iplt_data'] = []
                    
                else:
                    # No specific vehicle - show aggregated data by vehicle
                    context['showing_daily_records'] = False
                    
                    vehicle_aggregates = {}
                    for vehicle in filtered_vehicles:
                        reg_number = vehicle.get('registration_number', 'Unknown')
                        vendor = vehicle.get('vendor', '')
                        
                        # Create unique key: if showing all vendors, separate by vendor; otherwise group by registration
                        if selected_vendor:
                            # Single vendor selected - aggregate by registration number only
                            agg_key = reg_number
                            display_reg = reg_number
                            display_vendor = vendor
                        else:
                            # All vendors - keep separate records per (registration, vendor) combination
                            agg_key = f"{reg_number}|{vendor}"
                            display_reg = reg_number
                            display_vendor = vendor
                        
                        if agg_key not in vehicle_aggregates:
                            vehicle_aggregates[agg_key] = {
                                'registration_number': display_reg,
                                'vendor': display_vendor,
                                'vendor_display': get_vendor_display_name(display_vendor),
                                'energy_consumed_kwh': 0,
                                'energy_efficiency_kwh_per_km_sum': 0,
                                'distance_km': 0,
                                'total_discharge_percent': 0,
                                'record_count': 0
                            }
                        
                        # Sum metrics across multiple days for this vehicle-vendor combination
                        vehicle_aggregates[agg_key]['energy_consumed_kwh'] += float(vehicle.get('energy_consumed_kwh', 0))
                        vehicle_aggregates[agg_key]['energy_efficiency_kwh_per_km_sum'] += float(vehicle.get('energy_efficiency_kwh_per_km', 0))
                        vehicle_aggregates[agg_key]['distance_km'] += float(vehicle.get('distance_km', 0))
                        vehicle_aggregates[agg_key]['total_discharge_percent'] += float(vehicle.get('total_discharge_percent', 0))
                        vehicle_aggregates[agg_key]['record_count'] += 1
                    
                    # Convert aggregated data and calculate averages
                    aggregated_vehicles = []
                    for agg_key, data in vehicle_aggregates.items():
                        avg_efficiency = data['energy_efficiency_kwh_per_km_sum'] / data['record_count'] if data['record_count'] > 0 else 0
                        aggregated_vehicles.append({
                            'registration_number': data['registration_number'],
                            'vendor': data['vendor'],
                            'vendor_display': data['vendor_display'],
                            'energy_consumed_kwh': round(data['energy_consumed_kwh'], 2),
                            'energy_efficiency_kwh_per_km': round(avg_efficiency, 2),
                            'distance_km': round(data['distance_km'], 2),
                            'total_discharge_percent': round(data['total_discharge_percent'] / data['record_count'], 2),
                        })
                    
                    # Calculate metrics from aggregated vehicles
                    if aggregated_vehicles:
                        # Sort vehicles by efficiency (descending)
                        sorted_vehicles = sorted(aggregated_vehicles, key=lambda x: float(x['energy_efficiency_kwh_per_km']), reverse=True)
                        context['vehicles'] = sorted_vehicles
                        
                        # Calculate totals
                        total_energy_kwh = sum(float(v['energy_consumed_kwh']) for v in sorted_vehicles)
                        # Count unique vehicles (not records) when showing all vendors
                        if selected_vendor:
                            total_vehicles = len(sorted_vehicles)  # Single vendor - count all records
                        else:
                            # All vendors - count unique registrations
                            unique_registrations = set(v['registration_number'] for v in sorted_vehicles)
                            total_vehicles = len(unique_registrations)
                        avg_efficiency = sum(float(v['energy_efficiency_kwh_per_km']) for v in sorted_vehicles) / len(sorted_vehicles) if sorted_vehicles else 0
                        
                        context['summary'] = {
                            'total_vehicles': total_vehicles,
                            'total_energy_kwh': round(total_energy_kwh, 2),
                            'avg_efficiency': round(avg_efficiency, 2),
                        }
                        
                        # Prepare chart data with vendor grouping for side-by-side bars
                        if selected_vendor:
                            # Single vendor - simple bar chart
                            vehicle_labels = [v['registration_number'] for v in sorted_vehicles]
                            efficiency_values = [float(v['energy_efficiency_kwh_per_km']) for v in sorted_vehicles]
                            chart_colors = ['rgba(59, 130, 246, 0.8)'] * len(vehicle_labels)
                            
                            context['chart_labels'] = vehicle_labels
                            context['chart_data'] = efficiency_values
                            context['chart_colors'] = chart_colors
                            context['chart_type'] = 'single_vendor'
                            # Set empty multi-vendor data to avoid template errors
                            context['intangles_data'] = []
                            context['iplt_data'] = []
                        else:
                            # All vendors showing - check if multiple vendors exist for grouped chart
                            if context['has_multiple_vendors']:
                                # Multiple vendors - grouped bar chart by vehicle
                                vehicle_groups = {}
                                for v in sorted_vehicles:
                                    reg = v['registration_number']
                                    vendor = v['vendor']
                                    if reg not in vehicle_groups:
                                        vehicle_groups[reg] = {}
                                    vehicle_groups[reg][vendor] = float(v['energy_efficiency_kwh_per_km'])
                                
                                # Create labels and datasets
                                vehicle_labels = sorted(vehicle_groups.keys())
                                intangles_data = [vehicle_groups[reg].get('intangles', 0) for reg in vehicle_labels]
                                iplt_data = [vehicle_groups[reg].get('iplt', 0) for reg in vehicle_labels]
                                
                                context['chart_labels'] = vehicle_labels
                                context['intangles_data'] = intangles_data
                                context['iplt_data'] = iplt_data
                                context['chart_type'] = 'multi_vendor'
                                # Set empty single-vendor data to avoid template errors
                                context['chart_data'] = []
                                context['chart_colors'] = []
                            else:
                                # Single vendor - simple bar chart
                                vehicle_labels = [v['registration_number'] for v in sorted_vehicles]
                                efficiency_values = [float(v['energy_efficiency_kwh_per_km']) for v in sorted_vehicles]
                                chart_colors = ['rgba(59, 130, 246, 0.8)'] * len(vehicle_labels)
                                
                                context['chart_labels'] = vehicle_labels
                                context['chart_data'] = efficiency_values
                                context['chart_colors'] = chart_colors
                                context['chart_type'] = 'single_vendor'
                                context['intangles_data'] = []
                                context['iplt_data'] = []
                        
                        context['selected_vendor'] = selected_vendor
                    else:
                        context['errors'].append('No vehicle data found for the selected date range and project (after filtering vehicles with distance < 10 km or discharge < 10%).')
            else:
                context['errors'].append('Unable to fetch energy consumption data.')
            
        except Exception as e:
            logger.error(f"Error in battery_energy_consumption view: {e}")
            context['errors'].append(f"Error fetching data: {str(e)}")
    else:
        # Set defaults for first load
        end_date = date.today()
        start_date = end_date - timedelta(days=7)
        context['start_date'] = start_date
        context['end_date'] = end_date
        context['available_vendors'] = []  # No data yet, so no vendor options
        context['has_multiple_vendors'] = False
        context['selected_vendor'] = ''
        context['vendor_display_map'] = {}
    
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
        # Get vendors for this project - completely dynamic from API data
        # No hardcoded project-vendor mappings, discover from actual API responses
        vendors = getattr(settings, 'COMMON_VENDORS', ['intangles', 'iplt'])  # Configurable vendor list
        
        # Build API URL
        url = f"{PROCESSED_API_BASE_URL}/energy-efficiency"
        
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
                'vendor': vendor
            }
            
            try:
                # Step 1: Get first page to check pagination info
                initial_response = requests.get(
                    url,
                    params=initial_params,
                    headers=headers,
                    timeout=30
                )
                initial_response.raise_for_status()
                initial_data = initial_response.json()
                
                # Get pagination info
                total = initial_data.get("total", 0)
                total_pages = initial_data.get("total_pages", 1)
                page_size = initial_data.get("page_size", 100)
                
                # Start with first page data
                vendor_data = initial_data.get('data', [])
                
                # Step 2: Fetch remaining pages if any
                if total_pages > 1:
                    logger.info(f"Vendor {vendor}: Found {total_pages} pages, fetching all pages...")
                    
                    for page in range(2, total_pages + 1):
                        page_params = {**initial_params, "page": page, "page_size": page_size}
                        
                        try:
                            page_response = requests.get(
                                url,
                                params=page_params,
                                headers=headers,
                                timeout=30
                            )
                            page_response.raise_for_status()
                            page_data = page_response.json().get('data', [])
                            vendor_data.extend(page_data)
                            
                            logger.info(f"Vendor {vendor}: Fetched page {page}/{total_pages}: {len(page_data)} records")
                            
                        except Exception as e:
                            logger.error(f"Error fetching page {page} for vendor {vendor}: {e}")
                            continue
                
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