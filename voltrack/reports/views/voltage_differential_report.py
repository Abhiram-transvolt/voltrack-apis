from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from reports.services.voltage_differential_service import fetch_voltage_differentials
import logging
import json
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


@login_required
def voltage_differential_report(request):
    """
    Display voltage differential report with filtering options.
    """
    # Get selected project from context processor
    selected_project = request.session.get("selected_project")
    print("selected_project in view:", selected_project)  # Debug log

    # Calculate yesterday's date for defaults
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    
    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', yesterday)
    end_date = request.GET.get('end_date', yesterday)
    page = int(request.GET.get('page', 1))
    
    # Pagination settings
    items_per_page = 50
    
    # Initialize context
    context = {
        'records': [],
        'filter_params': {
            'vehicle_search': vehicle_search,
            'start_date': start_date,
            'end_date': end_date
        },
        'selected_project': selected_project,
        'page': page,
        'items_per_page': items_per_page,
        'total_records': 0,
        'total_pages': 0,
        'summary': {}
    }
    
    if selected_project:
        print(f"DEBUG: Fetching API data with vehicle_search={vehicle_search}, selected_project={selected_project}")
        
        try:
            # Fetch all data with pagination support
            all_records = []
            next_cursor = None
            has_next = True
            
            while has_next:
                params = {}
                
                if selected_project:
                    params['spv'] = selected_project  # Pass spv as params from context processor
                if vehicle_search:
                    params['registration_number'] = vehicle_search
                if start_date:
                    params['start_date'] = start_date
                if end_date:
                    params['end_date'] = end_date
                if next_cursor:
                    params['cursor'] = next_cursor  # Pass cursor for pagination
                
                response = fetch_voltage_differentials(**params)
                
                if response:
                    # Handle response - could be list or dict with 'data' and 'pagination' keys
                    if isinstance(response, dict):
                        records_batch = response.get('data', [])
                        pagination = response.get('pagination', {})
                        has_next = pagination.get('has_next', False)
                        next_cursor = pagination.get('next_cursor', None)
                    elif isinstance(response, list):
                        records_batch = response
                        has_next = False  # No pagination info for list response
                    else:
                        records_batch = []
                        has_next = False
                    
                    all_records.extend(records_batch)
                    
                    # If no cursor provided or has_next is False, stop fetching
                    if not has_next or not next_cursor:
                        has_next = False
                else:
                    has_next = False
                
                print(f"DEBUG: Fetched batch with {len(records_batch) if 'records_batch' in locals() else 0} records. has_next={has_next}")
            
            context['total_records'] = len(all_records)
            
            # Calculate summary statistics
            if all_records:
                # Total records
                total_records = len(all_records)
                
                # High diff vehicles: count unique vehicles where high_diff_count > 0
                high_diff_vehicles = len(
                    set(
                        r['registration_number'] for r in all_records
                        if int(r.get('high_diff_count', 0) or 0) > 0
                    )
                )
                
                # All vehicles affected
                vehicles_affected = len(set(r['registration_number'] for r in all_records))
                
                # Total high diff readings
                total_high_diff_readings = sum(int(r.get('high_diff_count', 0) or 0) for r in all_records)
                
                context['summary'] = {
                    'total_records': total_records,
                    'high_diff_vehicles': high_diff_vehicles,
                    'vehicles_affected': vehicles_affected,
                    'total_high_diff_readings': total_high_diff_readings
                }
                
                # Prepare chart data - aggregate high_diff_count by vehicle
                vehicle_high_diff = {}
                for record in all_records:
                    reg_number = record.get('registration_number', 'Unknown')
                    high_diff_count = int(record.get('high_diff_count', 0) or 0)
                    if reg_number not in vehicle_high_diff:
                        vehicle_high_diff[reg_number] = 0
                    vehicle_high_diff[reg_number] += high_diff_count
                
                # Sort descending by count
                sorted_vehicles = sorted(vehicle_high_diff.items(), key=lambda x: x[1], reverse=True)
                
                chart_vehicles = [v[0] for v in sorted_vehicles]
                chart_high_diffs = [v[1] for v in sorted_vehicles]
                
                context['chart_data'] = {
                    'vehicles': chart_vehicles,
                    'high_diffs': chart_high_diffs,
                    'json': json.dumps({
                        'vehicles': chart_vehicles,
                        'high_diffs': chart_high_diffs
                    })
                }
                
                # Pagination
                start_idx = (page - 1) * items_per_page
                end_idx = start_idx + items_per_page
                context['records'] = all_records[start_idx:end_idx]
                context['total_pages'] = (len(all_records) + items_per_page - 1) // items_per_page
                
                # Validate page number
                if page > context['total_pages']:
                    context['page'] = context['total_pages']
            else:
                context['summary'] = {
                    'total_records': 0,
                    'high_diff_vehicles': 0,
                    'vehicles_affected': 0,
                    'total_high_diff_readings': 0
                }
        
        except Exception as e:
            logger.error(f"Error in voltage_differential_report view: {str(e)}")
            context['error'] = "An error occurred while fetching data."
    
    return render(request, 'reports/voltage_differential_report.html', context)
