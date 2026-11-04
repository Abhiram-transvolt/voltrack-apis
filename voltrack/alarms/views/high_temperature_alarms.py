from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from alarms.services.high_temp_alarms_service import fetch_high_temp_alarms
import logging
import json
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

@login_required
def high_temperature_alarms(request):
    """
    Display high temperature alarms with filtering options.
    Only shows vehicles with max_temperature >= 40.
    Uses cursor-based pagination.
    """
    # Get filter parameters from request
    vehicle_search = request.GET.get('vehicle_search', '')
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    start_date = request.GET.get('start_date', '') or yesterday
    end_date = request.GET.get('end_date', '') or yesterday
    cursor = request.GET.get('cursor', '')
    selected_project = request.session.get('selected_project', 'ULTRATECH')
    
    # Build API params
    api_params = {
        'spv': selected_project,
        'limit': 2000,  # Fetch all available records for client-side filtering
    }
    
    if vehicle_search:
        api_params['registration_number'] = vehicle_search
    if start_date:
        api_params['start_date'] = start_date
    if end_date:
        api_params['end_date'] = end_date
    if cursor:
        api_params['cursor'] = cursor
    
    records = []
    pagination = {}
    error = None
    summary = None

    try:
        # Fetch data from service
        api_response = fetch_high_temp_alarms(**api_params)
    
    
        if api_response:
            # Extract data and pagination
            records = api_response.get('data', [])
            api_pagination = api_response.get('pagination', {})
        
            # Filter records: only show vehicles with max_temperature >= 40
            filtered_records = [
                record for record in records 
                if record.get('max_temperature') and record['max_temperature'] >= 40
            ]
        
            # Calculate summary statistics from all filtered records
            if filtered_records:
                max_temps = [r.get('max_temperature', 0) for r in filtered_records if r.get('max_temperature')]
                min_temps = [r.get('min_temperature', 0) for r in filtered_records if r.get('min_temperature')]
            
                summary = {
                    'total_events': len(filtered_records),
                    'unique_vehicles': len(set(r.get('registration_number') for r in filtered_records)),
                    'highest_temp': max(max_temps) if max_temps else 0,
                    'average_max_temp': sum(max_temps) / len(max_temps) if max_temps else 0,
                }
        
            # Use API pagination with cursor
            pagination = {
                'next_cursor': api_pagination.get('next_cursor'),
                'has_next': api_pagination.get('has_next', False),
                'limit': api_pagination.get('limit', 2000),
            }
        
            records = filtered_records
        else:
            error = "Failed to fetch high temperature alarms data. Please try again."
    
    except Exception:
        # Full traceback goes to the log; the user only sees a generic message.
        logger.exception("Error in high_temperature_alarms view")
        records, pagination, summary = [], {}, None
        error = "We couldn't load this data right now. Please try again in a few minutes."

    # Filter params for template
    filter_params = {
        'vehicle_search': vehicle_search,
        'start_date': start_date,
        'end_date': end_date,
    }
    
    context = {
        'records': records,
        'records_json': json.dumps(records),
        'filter_params': filter_params,
        'pagination': pagination,
        'summary': summary,
        'error': error,
        'selected_project': selected_project,
    }
    
    return render(request, 'alarms/high_temperature_alarms.html', context)
