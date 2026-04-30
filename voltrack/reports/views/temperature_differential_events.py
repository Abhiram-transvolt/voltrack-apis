from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from reports.services.high_temperature_differential_service import (
    fetch_temperature_differentials
)
import logging
import json
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


@login_required
def temperature_differential_report(request):
    """
    Display temperature differential report with filtering options.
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
                
                api_response = fetch_temperature_differentials(**params)
                
                if api_response:
                    # Handle response - could be list or dict with 'data' and 'pagination' keys
                    if isinstance(api_response, dict):
                        records_batch = api_response.get('data', [])
                        pagination = api_response.get('pagination', {})
                        has_next = pagination.get('has_next', False)
                        next_cursor = pagination.get('next_cursor', None)
                    elif isinstance(api_response, list):
                        records_batch = api_response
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
            
            total_records = len(all_records)
            context['total_records'] = total_records
            
            # Calculate pagination
            total_pages = (total_records + items_per_page - 1) // items_per_page
            context['total_pages'] = total_pages
            
            # Validate page number
            if page < 1:
                page = 1
            elif page > total_pages and total_pages > 0:
                page = total_pages
            
            context['page'] = page
            
            # Get paginated records
            start_idx = (page - 1) * items_per_page
            end_idx = start_idx + items_per_page
            paginated_records = all_records[start_idx:end_idx]
            context['records'] = paginated_records
            
            # Calculate summary statistics
            # Count unique vehicles with high_diff_count > 0
            high_diff_vehicles = len(set(
                record.get('registration_number') for record in all_records 
                if int(record.get('high_diff_count', 0) or 0) > 0
            ))
            vehicles_count = len(set(record.get('registration_number') for record in all_records))
            
            context['summary'] = {
                'total_records': total_records,
                'high_diff_vehicles': high_diff_vehicles,
                'vehicles_affected': vehicles_count
            }
            
            # Prepare chart data - high diff count by vehicle (use all records for chart)
            vehicle_high_diff = {}
            for record in all_records:
                reg_number = record.get('registration_number', 'Unknown')
                high_diff_count = int(record.get('high_diff_count', 0) or 0)
                
                # Sum high diff count if vehicle appears multiple times
                if reg_number not in vehicle_high_diff:
                    vehicle_high_diff[reg_number] = 0
                vehicle_high_diff[reg_number] += high_diff_count
            
            # Sort by high diff count descending
            sorted_vehicles = sorted(vehicle_high_diff.items(), key=lambda x: x[1], reverse=True)
            
            context['chart_data'] = {
                'vehicles': [v[0] for v in sorted_vehicles],
                'high_diffs': [v[1] for v in sorted_vehicles],
                'json': json.dumps({
                    'vehicles': [v[0] for v in sorted_vehicles],
                    'high_diffs': [v[1] for v in sorted_vehicles]
                })
            }
            
            print(f"DEBUG: Records prepared - total: {total_records}, page: {page} of {total_pages}, chart vehicles: {len(sorted_vehicles)}")
        
        except Exception as e:
            logger.error(f"Error in temperature_differential_report view: {str(e)}")
            context['error'] = "An error occurred while fetching data."
    else:
        print("DEBUG: Skipping API call - no selected_project provided")
    
    return render(request, 'reports/temperature_differential_reports.html', context)
