from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from alarms.services.low_soc_alarms_service import fetch_low_soc_sessions
import logging
import json
from datetime import datetime, timedelta
from collections import Counter

logger = logging.getLogger(__name__)


@login_required
def low_soc_alarms(request):
    """
    Display low SOC alarms/sessions with filtering and vehicle count chart.
    """
    # Get selected project from session
    selected_project = request.session.get("selected_project")
    
    # Calculate yesterday's date for defaults
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    
    # Get filter parameters from GET request
    start_date = request.GET.get('start_date', yesterday) or yesterday
    end_date = request.GET.get('end_date', yesterday) or yesterday
    vehicle_search = request.GET.get('vehicle_search', '')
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
        'summary': {},
        'chart_html': None
    }
    
    if selected_project:
        try:
            # Build API parameters
            params = {
                'spv': selected_project,
                'start_date': start_date,
                'end_date': end_date
            }
            
            if vehicle_search:
                params['registration_number'] = vehicle_search
            
            # Fetch low SOC sessions from API
            # Service contract: Returns {'data': [...], 'pagination': {...}} or None
            api_response = fetch_low_soc_sessions(**params)
            
            if api_response is None:
                logger.warning("API returned None or error occurred")
                context['error'] = "Failed to fetch low SOC sessions data from API."
            else:
                # Trusted contract: api_response always has 'data' key if not None
                all_records = api_response.get('data', [])
                
                # Remove specified fields from each record
                fields_to_remove = ['readings_count', 'source', 'vendor']
                cleaned_records = []
                
                for record in all_records:
                    cleaned_record = {k: v for k, v in record.items() if k not in fields_to_remove}
                    cleaned_records.append(cleaned_record)
                
                total_records = len(cleaned_records)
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
                
                # Get paginated records for display
                start_idx = (page - 1) * items_per_page
                end_idx = start_idx + items_per_page
                paginated_records = cleaned_records[start_idx:end_idx]
                context['records'] = paginated_records
                
                # Count low SOC sessions by vehicle (use all records)
                vehicle_session_count = Counter()
                
                for record in cleaned_records:
                    registration_number = record.get('registration_number', 'Unknown')
                    vehicle_session_count[registration_number] += 1
                
                # Summary statistics
                unique_vehicles = len(vehicle_session_count)
                
                context['summary'] = {
                    'total_sessions': total_records,
                    'unique_vehicles': unique_vehicles,
                }
                
                # Create Plotly chart data
                if vehicle_session_count:
                    sorted_vehicles = sorted(vehicle_session_count.items(), key=lambda x: x[1], reverse=True)
                    vehicles = [v[0] for v in sorted_vehicles]
                    counts = [v[1] for v in sorted_vehicles]
                    
                    # Create Plotly chart HTML
                    chart_data = {
                        'vehicles': vehicles,
                        'counts': counts
                    }
                    
                    context['chart_data'] = json.dumps(chart_data)
                
                logger.info(f"Low SOC alarms: Total records: {total_records}, Unique vehicles: {unique_vehicles}")
        
        except Exception as e:
            # Full traceback goes to the log; the user only sees a generic message.
            logger.exception("Error in low_soc_alarms view")
            context['error'] = "We couldn't load this data right now. Please try again in a few minutes."
    else:
        context['error'] = "No project selected. Please select a project first."
    
    return render(request, 'alarms/low_soc_alarms.html', context)
