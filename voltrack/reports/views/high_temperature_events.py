from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from reports.services.high_temperature_events_service import (
    fetch_high_temperature_events
)
import logging
import json
import csv
from datetime import datetime, timedelta
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

HIGH_TEMP_THRESHOLD = 40.0


def _max_temp(record):
    try:
        return float(record.get('max_temperature'))
    except (TypeError, ValueError):
        return float('-inf')


def _duration_minutes(value):
    """High-temperature duration in minutes (1 decimal), or None. Accepts "HH:MM:SS" or a number of minutes."""
    if value in (None, ''):
        return None
    text = str(value).strip()
    try:
        if ':' in text:
            parts = [float(p) for p in text.split(':')]
            while len(parts) < 3:
                parts.insert(0, 0.0)
            hours, minutes, seconds = parts[-3:]
            return round(hours * 60 + minutes + seconds / 60, 1)
        return round(float(text), 1)
    except ValueError:
        return None


@login_required
def high_temperature_events_report(request):
    """
    Display high temperature events report with filtering options.
    """
    # Get selected project from context processor
    selected_project = request.session.get("selected_project")
    print("selected_project in view:", selected_project)  # Debug log

    # Calculate yesterday's date for defaults
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    
    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', yesterday)
    end_date = request.GET.get('end_date', yesterday)
    temp_filter = 'high' if request.GET.get('temp_filter') == 'high' else ''
    table_vehicle = request.GET.get('table_vehicle', '').strip()
    table_status = request.GET.get('table_status', '').strip()
    table_min_temp = request.GET.get('table_min_temp', '').strip()
    try:
        min_temp_value = float(table_min_temp) if table_min_temp else None
    except ValueError:
        min_temp_value, table_min_temp = None, ''
    page = int(request.GET.get('page', 1))
    
    # Pagination settings
    items_per_page = 50
    
    # Initialize context
    context = {
        'records': [],
        'filter_params': {
            'vehicle_search': vehicle_search,
            'start_date': start_date,
            'end_date': end_date,
            'temp_filter': temp_filter,
            'table_vehicle': table_vehicle,
            'table_status': table_status,
            'table_min_temp': table_min_temp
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
                
                api_response = fetch_high_temperature_events(**params)
                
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
            
            # High temp events: one per vehicle per day, only when the day's
            # max temperature is above the threshold (not the API's raw count).
            high_events = {}
            for record in all_records:
                if _max_temp(record) <= HIGH_TEMP_THRESHOLD:
                    continue
                key = (record.get('registration_number'), record.get('dt'))
                existing = high_events.get(key)
                if existing is None or _max_temp(record) > _max_temp(existing):
                    high_events[key] = record
            high_records = list(high_events.values())

            summary_total_records = len(all_records)
            summary_vehicles = len(set(r.get('registration_number') for r in all_records))
            summary_high_vehicles = len(set(r.get('registration_number') for r in high_records))

            # KPI card filter: show only high temperature records in the table
            if temp_filter == 'high':
                all_records = sorted(high_records, key=_max_temp, reverse=True)

            context['status_options'] = sorted(
                {r.get('status') for r in all_records if r.get('status')}
            )

            # Filters above the table (applied before pagination)
            if table_vehicle:
                all_records = [
                    r for r in all_records
                    if table_vehicle.lower() in str(r.get('registration_number', '')).lower()
                ]
            if table_status:
                all_records = [r for r in all_records if r.get('status') == table_status]
            if min_temp_value is not None:
                all_records = [r for r in all_records if _max_temp(r) >= min_temp_value]

            # Highest max temperature first (records with no temperature go last)
            all_records = sorted(all_records, key=_max_temp, reverse=True)

            extra = {k: v for k, v in (
                ('temp_filter', temp_filter), ('table_vehicle', table_vehicle),
                ('table_status', table_status), ('table_min_temp', table_min_temp)) if v}
            context['extra_qs'] = ('&' + urlencode(extra)) if extra else ''
            context['table_filtered'] = bool(table_vehicle or table_status or min_temp_value is not None)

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
            paginated_records = [
                {**r, 'high_temp_duration_min': _duration_minutes(r.get('high_temp_duration'))}
                for r in all_records[start_idx:end_idx]
            ]
            context['records'] = paginated_records
            
            context['summary'] = {
                'total_records': summary_total_records,
                'high_temp_vehicles': summary_high_vehicles,
                'vehicles_affected': summary_vehicles,
            }

            # Chart (multi-day ranges only): number of days each vehicle had a
            # high temp event, counted from the records (one per vehicle/day).
            vehicle_days = {}
            for record in high_records:
                reg_number = record.get('registration_number') or 'Unknown'
                vehicle_days[reg_number] = vehicle_days.get(reg_number, 0) + 1
            sorted_vehicles = sorted(vehicle_days.items(), key=lambda x: x[1], reverse=True)

            if sorted_vehicles and start_date != end_date:
                context['chart_data'] = {
                    'vehicles': [v[0] for v in sorted_vehicles],
                    'high_temps': [v[1] for v in sorted_vehicles],
                    'json': json.dumps({
                        'vehicles': [v[0] for v in sorted_vehicles],
                        'high_temps': [v[1] for v in sorted_vehicles]
                    })
                }
            
            print(f"DEBUG: Records prepared - total: {total_records}, page: {page} of {total_pages}, chart vehicles: {len(sorted_vehicles)}")
        
        except Exception as e:
            logger.error(f"Error in high_temperature_events_report view: {str(e)}")
            context['error'] = "An error occurred while fetching data."
    
    return render(request, 'reports/high_temperature_events_report.html', context)


@login_required
def high_temperature_events_download_csv(request):
    """Return all high temperature events for the selected date range as a CSV file."""
    selected_project = request.session.get("selected_project")
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', yesterday)
    end_date = request.GET.get('end_date', yesterday)

    all_records = []

    if selected_project:
        try:
            next_cursor = None
            has_next = True

            while has_next:
                params = {'spv': selected_project}
                if vehicle_search:
                    params['registration_number'] = vehicle_search
                if start_date:
                    params['start_date'] = start_date
                if end_date:
                    params['end_date'] = end_date
                if next_cursor:
                    params['cursor'] = next_cursor

                api_response = fetch_high_temperature_events(**params)

                if api_response:
                    if isinstance(api_response, dict):
                        records_batch = api_response.get('data', [])
                        pagination = api_response.get('pagination', {})
                        has_next = pagination.get('has_next', False)
                        next_cursor = pagination.get('next_cursor', None)
                    elif isinstance(api_response, list):
                        records_batch = api_response
                        has_next = False
                    else:
                        records_batch = []
                        has_next = False

                    all_records.extend(records_batch)

                    if not has_next or not next_cursor:
                        has_next = False
                else:
                    has_next = False

        except Exception as e:
            logger.error(f"Error fetching data for CSV export: {str(e)}")

    filename = f"high_temperature_events_{selected_project or 'export'}_{start_date}_to_{end_date}.csv"
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    writer.writerow([
        'Vehicle', 'Max Temperature (°C)', 'Min Temperature (°C)',
        'Pack A Max (°C)', 'Pack B Max (°C)', 'Pack C Max (°C)',
        'Max Temp Time', 'Status', 'High Temp Count', 'High Temp Duration', 'Date'
    ])

    for record in all_records:
        writer.writerow([
            record.get('registration_number', ''),
            record.get('max_temperature', ''),
            record.get('min_temperature', ''),
            record.get('max_temp_pack_a', ''),
            record.get('max_temp_pack_b', ''),
            record.get('max_temp_pack_c', ''),
            record.get('max_temp_time', ''),
            record.get('status', ''),
            record.get('high_temp_readings_count', ''),
            record.get('high_temp_duration', ''),
            record.get('dt', ''),
        ])

    return response
