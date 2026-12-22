from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from alarms.services.over_and_under_voltage_service import fetch_over_and_under_voltage_data
import logging
import json
import csv
import re
from datetime import datetime, timedelta
from collections import Counter

import math

from dashboard.export_safety import download_unavailable, safe_text
from dashboard.spv_registry import DEFAULT_VOLTAGE_LIMITS, config_for

logger = logging.getLogger(__name__)

# The status as the page shows it.
STATUS_LABELS = {'over': 'Over Voltage', 'under': 'Under Voltage', 'normal': 'Normal'}


def _safe_filename_part(value):
    return re.sub(r'[^a-zA-Z0-9_-]+', '_', str(value or '').strip()).strip('_') or 'na'


def get_voltage_thresholds(spv):
    """
    Get voltage thresholds based on SPV (Selected Project/Vendor).
    
    Args:
        spv (str): Project/SPV identifier
    
    Returns:
        dict: Contains 'over_threshold' and 'under_threshold' voltages
    """
    config = config_for(spv)
    over, under = config.voltage_limits if config else DEFAULT_VOLTAGE_LIMITS
    return {
        'over_threshold': over,
        'under_threshold': under
    }


def classify_vehicle_voltage(record, thresholds):
    """
    Classify a vehicle as over-voltage, under-voltage, or normal.
    
    Args:
        record (dict): Vehicle voltage record
        thresholds (dict): Over and under voltage thresholds
    
    Returns:
        str: Classification - 'over', 'under', or 'normal'
    """
    voltage_max = _safe_float(record.get('voltage_max'))
    voltage_min = _safe_float(record.get('voltage_min'))
    
    if voltage_max > thresholds['over_threshold']:
        return 'over'
    elif voltage_min < thresholds['under_threshold']:
        return 'under'
    else:
        return 'normal'


def generate_csv_download(records, start_date, end_date):
    """
    Generate CSV download response for voltage records.
    
    Args:
        records (list): List of voltage event records
        start_date (str): Start date for filtering
        end_date (str): End date for filtering
    Returns:
        HttpResponse: CSV file download response
    """
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    filename = f"over_under_voltage_{_safe_filename_part(start_date)}_to_{_safe_filename_part(end_date)}.csv"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\uFEFF')        # BOM: Excel reads the file as UTF-8

    writer = csv.writer(response)

    # Write header
    headers = ['Vehicle', 'Status', 'Voltage Min (V)', 'Voltage Max (V)',
               'Current Min', 'Current Max', 'Date']
    writer.writerow(headers)

    def number(value):
        # 0 is a real reading; only a missing / non-numeric value is left blank.
        try:
            number_value = float(value)
        except (TypeError, ValueError):
            return ''
        return f"{number_value:.2f}" if math.isfinite(number_value) else ''      # nan / inf are not readings

    # Write data rows
    for record in records:
        row = [
            safe_text(str(record.get('registration_number') or '')),
            STATUS_LABELS.get(record.get('voltage_status'), record.get('voltage_status', '')),
            number(record.get('voltage_min')),
            number(record.get('voltage_max')),
            number(record.get('current_min')),
            number(record.get('current_max')),
            safe_text(str(record.get('dt') or '')),
        ]
        writer.writerow(row)

    return response


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def sort_voltage_records(records, sort_by, sort_order):
    reverse_order = sort_order == 'desc'

    if sort_by in ['voltage_min', 'voltage_max', 'current_min', 'current_max']:
        key_fn = lambda row: _safe_float(row.get(sort_by, 0))
    else:
        key_fn = lambda row: str(row.get(sort_by, '')).lower()

    return sorted(records, key=key_fn, reverse=reverse_order)


@login_required
def over_and_under_voltage(request):
    """
    Display over and under voltage alarms with filtering, sorting, and vehicle count chart.
    """
    # Get selected project from session
    selected_project = request.session.get("selected_project")
    
    # Calculate yesterday's date for defaults
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    
    # Get filter parameters from GET request
    start_date = request.GET.get('start_date', yesterday) or yesterday
    end_date = request.GET.get('end_date', yesterday) or yesterday
    vehicle_search = request.GET.get('vehicle_search', '')
    try:
        page = int(request.GET.get('page', 1))
    except (TypeError, ValueError):
        page = 1
    
    # Get sorting parameters
    sort_by = request.GET.get('sort_by', 'registration_number')
    sort_order = request.GET.get('sort_order', 'asc')
    
    # Check if CSV download is requested
    download_csv = request.GET.get('download_csv') == '1'
    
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
        'chart_data': None,
        'sort_by': sort_by,
        'sort_order': sort_order
    }
    
    if selected_project:
        try:
            # Get voltage thresholds based on SPV
            thresholds = get_voltage_thresholds(selected_project)
            
            # Build API parameters
            params = {
                'spv': selected_project,
                'start_date': start_date,
                'end_date': end_date
            }
            
            if vehicle_search:
                params['registration_number'] = vehicle_search
            
            # Fetch over and under voltage data from API
            # Service contract: Returns {'data': [...], 'pagination': {...}} or None
            api_response = fetch_over_and_under_voltage_data(**params)
            
            if api_response is None:
                logger.warning("API returned None or error occurred")
                context['error'] = "We couldn't load this data right now. Please try again in a few minutes."
            else:
                # Trusted contract: api_response always has 'data' key if not None
                all_records = api_response.get('data', [])
                
                # Remove specified fields from each record and classify voltage
                fields_to_remove = ['source', 'vendor', 'readings_count', 
                                   'a_voltage_min', 'a_voltage_max', 'b_voltage_min', 'b_voltage_max', 
                                   'c_voltage_min', 'c_voltage_max',
                                   'a_current_min', 'a_current_max', 'b_current_min', 'b_current_max', 
                                   'c_current_min', 'c_current_max',
                                   'a_cell_voltage_minimum', 'a_cell_voltage_maximum', 
                                   'b_cell_voltage_minimum', 'b_cell_voltage_maximum', 
                                   'c_cell_voltage_minimum']
                cleaned_records = []
                
                for record in all_records:
                    # Classify voltage status
                    classification = classify_vehicle_voltage(record, thresholds)
                    
                    # Skip normal voltage records (only show over/under)
                    if classification == 'normal':
                        continue
                    
                    cleaned_record = {k: v for k, v in record.items() if k not in fields_to_remove}
                    cleaned_record['voltage_status'] = classification
                    cleaned_records.append(cleaned_record)
                
                # Apply sorting
                cleaned_records = sort_voltage_records(cleaned_records, sort_by, sort_order)
                
                total_records = len(cleaned_records)
                context['total_records'] = total_records
                
                # Handle CSV download: every record in the range (not just the page on screen),
                # narrowed to Over / Under when the page's status filter is set.
                if download_csv:
                    status = request.GET.get('status', 'all')
                    export_records = (
                        [r for r in cleaned_records if r.get('voltage_status') == status]
                        if status in ('over', 'under') else cleaned_records
                    )
                    return generate_csv_download(export_records, start_date, end_date)
                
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
                
                # Count over/under voltage events by vehicle
                over_voltage_count = Counter()
                under_voltage_count = Counter()
                
                for record in cleaned_records:
                    registration_number = record.get('registration_number', 'Unknown')
                    status = record.get('voltage_status', 'normal')
                    
                    if status == 'over':
                        over_voltage_count[registration_number] += 1
                    elif status == 'under':
                        under_voltage_count[registration_number] += 1
                
                # Summary statistics
                unique_vehicles_over = len(over_voltage_count)
                unique_vehicles_under = len(under_voltage_count)
                total_over_events = sum(over_voltage_count.values())
                total_under_events = sum(under_voltage_count.values())
                
                context['summary'] = {
                    'total_events': total_records,
                    'over_voltage_events': total_over_events,
                    'under_voltage_events': total_under_events,
                    'vehicles_with_over': unique_vehicles_over,
                    'vehicles_with_under': unique_vehicles_under,
                }
                
                # Create chart data - vehicles by over/under voltage count
                if over_voltage_count or under_voltage_count:
                    # Combine both counters
                    all_vehicles = set(list(over_voltage_count.keys()) + list(under_voltage_count.keys()))
                    sorted_vehicles = sorted(all_vehicles)
                    
                    over_counts = [over_voltage_count.get(v, 0) for v in sorted_vehicles]
                    under_counts = [under_voltage_count.get(v, 0) for v in sorted_vehicles]
                    
                    # Create Plotly chart data
                    chart_data = {
                        'vehicles': sorted_vehicles,
                        'over_counts': over_counts,
                        'under_counts': under_counts
                    }
                    
                    context['chart_data'] = json.dumps(chart_data)
                
                logger.info(f"Over/Under Voltage: Total events: {total_records}, Over: {total_over_events}, Under: {total_under_events}")
        
        except Exception as e:
            # Full traceback goes to the log; the user only sees a generic message.
            logger.exception("Error in over_and_under_voltage view")
            context['error'] = "We couldn't load this data right now. Please try again in a few minutes."
    else:
        context['error'] = "No project selected. Please select a project first."
    
    if download_csv:
        # Falling through would just re-draw the page and look like nothing happened.
        return download_unavailable(context.get('error'))
    return render(request, 'alarms/over_and_under_voltage.html', context)
