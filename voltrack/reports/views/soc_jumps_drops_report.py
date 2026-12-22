import csv

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from dashboard.project_routing import build_project_prefixed_path
from django.contrib.auth.decorators import login_required
from reports.services.soc_jumps_and_drops_service import (
    fetch_soc_jumps_and_drops,
    process_soc_data
)
from collections import defaultdict
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dashboard.export_safety import safe_text
from dashboard.spv_registry import config_for

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
MAX_EXPORT_DAYS = 93            # a download is built while the user waits, so the range is bounded


class IncompleteFetch(Exception):
    """A later page of the API failed, so what arrived is only part of the data."""


def _soc_change_value(soc_change):
    """Coerce a soc_change value to a float for sorting; unparsable values sort last."""
    try:
        return float(str(soc_change).replace('%', '').replace('+', '').strip())
    except (TypeError, ValueError):
        return float('-inf')


def _fetch_merged_response(selected_project, start_date, end_date, strict=False):
    """Every page of the API for the project and dates, merged into one response (a dict with
    'data', or a list). None when nothing came back. With ``strict``, a page that fails after the first
    raises IncompleteFetch instead of quietly ending the list there."""
    all_api_responses = []
    next_cursor = None
    has_next = True

    while has_next:
        params = {}

        if selected_project:
            params['spv'] = selected_project  # Pass spv as params from context processor
            # Add vendor parameter based on selected project
            config = config_for(selected_project)
            if config and config.soc_jumps_vendor:
                params['vendor'] = config.soc_jumps_vendor
        if start_date:
            params['start_date'] = start_date
        if end_date:
            params['end_date'] = end_date
        if next_cursor:
            params['cursor'] = next_cursor  # Pass cursor for pagination

        api_response = fetch_soc_jumps_and_drops(**params)
        logger.debug("SOC jumps/drops API response received: %s", api_response is not None)

        if api_response:
            # Handle response - could be list or dict with 'data' and 'pagination' keys
            if isinstance(api_response, dict):
                all_api_responses.append(api_response)
                pagination = api_response.get('pagination', {})
                has_next = pagination.get('has_next', False)
                next_cursor = pagination.get('next_cursor', None)
            elif isinstance(api_response, list):
                all_api_responses.append(api_response)
                has_next = False  # No pagination info for list response
            else:
                has_next = False

            logger.debug("SOC jumps/drops batch fetched. has_next=%s", has_next)
        else:
            if strict and all_api_responses:
                raise IncompleteFetch("a page of the SOC jumps/drops API failed")
            has_next = False

    if not all_api_responses:
        return None

    # Merge all responses
    if isinstance(all_api_responses[0], dict):
        merged_response = {'data': []}
        for response in all_api_responses:
            if isinstance(response, dict) and 'data' in response:
                merged_response['data'].extend(response.get('data', []))
    else:
        merged_response = []
        for response in all_api_responses:
            if isinstance(response, list):
                merged_response.extend(response)
    return merged_response


def _filter_by_vehicle(merged_response, vehicle_search):
    """Keep only the events whose registration number contains ``vehicle_search``."""
    if not vehicle_search:
        return merged_response
    needle = vehicle_search.lower()
    if isinstance(merged_response, dict) and 'data' in merged_response:
        merged_response['data'] = [
            event for event in merged_response['data']
            if needle in event.get('registration_number', '').lower()
        ]
    elif isinstance(merged_response, list):
        merged_response = [
            event for event in merged_response
            if needle in event.get('registration_number', '').lower()
        ]
    return merged_response


EXPORT_COLUMNS = [
    # (heading, event key) -- the same columns, in the same order, as the table on the page
    ('Vehicle', 'registration_number'),
    ('Event Type', 'event_type'),
    ('SOC Before (%)', 'soc_before'),
    ('SOC After (%)', 'soc_after'),
    ('Change (%)', 'soc_change'),
    ('Rate (%/min)', 'rate_per_minute'),
    ('Time Before', 'time_before'),
    ('Time After', 'time_after'),
    ('Time Delta (sec)', 'time_delta_seconds'),
    ('SPV', 'spv'),
]


@login_required
def soc_jumps_drops_export(request):
    """
    Download EVERY event for the page's filters (all pages, not just the one on screen) as a CSV that
    Excel opens. Same project, vehicle search and dates as the page; ``q`` is the page's search box.
    """
    selected_project = request.session.get("selected_project")
    yesterday = (datetime.now(IST) - timedelta(days=1)).strftime('%Y-%m-%d')
    week_ago = (datetime.now(IST) - timedelta(days=6)).strftime('%Y-%m-%d')
    vehicle_search = request.GET.get('vehicle_search', '').strip()
    start_date = request.GET.get('start_date') or week_ago
    end_date = request.GET.get('end_date') or yesterday
    term = request.GET.get('q', '').strip().lower()

    try:
        first = datetime.strptime(start_date, '%Y-%m-%d')
        last = datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        return HttpResponse("Please choose valid dates.", status=400, content_type='text/plain; charset=utf-8')
    if last < first or (last - first).days >= MAX_EXPORT_DAYS:
        return HttpResponse(f"Please choose a date range of up to {MAX_EXPORT_DAYS} days.", status=400,
                            content_type='text/plain; charset=utf-8')

    try:
        # strict: a download must be all of the data or an error, never a quietly shortened file
        merged = _fetch_merged_response(selected_project, start_date, end_date, strict=True)
    except Exception:
        logger.exception("soc_jumps_drops_export failed for %s %s..%s", selected_project, start_date, end_date)
        merged = None
    if merged is None:
        return HttpResponse("We couldn't prepare the download right now. Please try again in a few minutes.",
                            status=502, content_type='text/plain; charset=utf-8')

    events = process_soc_data(_filter_by_vehicle(merged, vehicle_search))['events']
    events = sorted(events, key=lambda e: _soc_change_value(e.get('soc_change')), reverse=True)

    rows = []
    for event in events:
        record = dict(event)
        record['spv'] = record.get('spv') or selected_project or ''
        record['event_type'] = str(record.get('event_type') or '').upper()
        if term and term not in ' '.join(str(record.get(key, '')) for _h, key in EXPORT_COLUMNS).lower():
            continue
        rows.append([safe_text(record.get(key, '')) for _h, key in EXPORT_COLUMNS])

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    name = f"soc_jumps_drops_{selected_project or 'report'}_{start_date}_to_{end_date}.csv"
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    response.write('\ufeff')          # byte-order mark, so Excel reads it as UTF-8
    writer = csv.writer(response)
    writer.writerow([heading for heading, _key in EXPORT_COLUMNS])
    writer.writerows(rows)
    return response


@login_required
def soc_jumps_drops_report(request):
    """
    Display SOC jumps and drops report with filtering options.
    """
    # # Get selected project from context processor
    selected_project = request.session.get("selected_project")
    print("selected_project in view:", selected_project)  # Debug log

    # Calculate default dates: last 7 days
    yesterday = (datetime.now(IST) - timedelta(days=1)).strftime('%Y-%m-%d')
    seven_days_ago = (datetime.now(IST) - timedelta(days=6)).strftime('%Y-%m-%d')  # inclusive 7 days ending yesterday
    
    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', seven_days_ago)
    end_date = request.GET.get('end_date', yesterday)
    page = int(request.GET.get('page', 1))
    DarkTheme=request.session.get('theme') == 'dark'
    
    
    # Pagination settings
    items_per_page = 50
    
    # # Debug logging
    # print(f"DEBUG: selected_project='{selected_project}', vehicle_search='{vehicle_search}'")
    # print(f"DEBUG: start_date='{start_date}', end_date='{end_date}'")
    
    # Initialize context
    context = {
        'events': [],
        'event_counts': {'jump': 0, 'drop': 0, 'total': 0},
        'summary': {},
        'filter_params': {
            'vehicle_search': vehicle_search,
            'start_date': start_date,
            'end_date': end_date
        },
        'chart_data': {
            'vehicles': [],
            'jumps': [],
            'drops': []
        },
        'selected_project': selected_project,
        # project in the URL, so the download is for THIS page's project whatever another tab did
        'export_url': build_project_prefixed_path(reverse('reports:soc_jumps_drops_export'), selected_project),
        'page': page,
        'items_per_page': items_per_page,
        'total_events': 0,
        'total_pages': 0
    }
    context['dark_theme'] = DarkTheme
    
    # # Fetch data if filters are provided or project exists
    # print(f"DEBUG: Checking if should fetch - vehicle_search: {bool(vehicle_search)}, selected_project: {bool(selected_project)}")
    
    # Always fetch data by default
    try:
        merged_response = _fetch_merged_response(selected_project, start_date, end_date)

        if merged_response is not None:
            merged_response = _filter_by_vehicle(merged_response, vehicle_search)

            # Process the merged response
            processed_data = process_soc_data(merged_response)
            context.update(processed_data)
            
            # Get all events before pagination, sorted by SOC change (max to min).
            # Sorting here (not client-side) so the order holds across pages.
            all_events = sorted(
                processed_data['events'],
                key=lambda event: _soc_change_value(event.get('soc_change')),
                reverse=True
            )
            total_events = len(all_events)
            context['total_events'] = total_events
            
            # Calculate pagination
            total_pages = (total_events + items_per_page - 1) // items_per_page
            context['total_pages'] = total_pages
            
            # Validate page number
            if page < 1:
                page = 1
            elif page > total_pages and total_pages > 0:
                page = total_pages
            
            context['page'] = page
            
            # Get paginated events
            start_idx = (page - 1) * items_per_page
            end_idx = start_idx + items_per_page
            paginated_events = all_events[start_idx:end_idx]
            context['events'] = paginated_events

            # Keep the complete event set available to the drill-down modal,
            # including events that are on a different table page.
            context['all_events_json'] = json.dumps([{
                'registration_number': event.get('registration_number', ''),
                'event_type': event.get('event_type', ''),
                'soc_change': event.get('soc_change'),
                'time_before': event.get('time_before', ''),
                'time_after': event.get('time_after', ''),
            } for event in all_events])
            
            # Prepare chart data - count events by vehicle and event type (use all events for chart).
            # Also collect each event's magnitude (soc_change) + timestamp so the chart
            # hover can list the individual events behind each bar.
            vehicle_events = defaultdict(lambda: {'jump': 0, 'drop': 0, 'jump_details': [], 'drop_details': []})
            for event in all_events:
                reg_number = event.get('registration_number', 'Unknown')
                event_type = event.get('event_type', 'unknown')
                if event_type in ('jump', 'drop'):
                    vehicle_events[reg_number][event_type] += 1
                    vehicle_events[reg_number][f'{event_type}_details'].append({
                        'magnitude': event.get('soc_change'),
                        'timestamp': event.get('time_after') or event.get('time_before'),
                    })

            # Sort by registration number
            sorted_vehicles = sorted(vehicle_events.items())

            context['chart_data'] = {
                'vehicles': [v[0] for v in sorted_vehicles],
                'jumps': [v[1]['jump'] for v in sorted_vehicles],
                'drops': [v[1]['drop'] for v in sorted_vehicles],
                'json': json.dumps({
                    'vehicles': [v[0] for v in sorted_vehicles],
                    'jumps': [v[1]['jump'] for v in sorted_vehicles],
                    'drops': [v[1]['drop'] for v in sorted_vehicles],
                    'jump_details': [v[1]['jump_details'] for v in sorted_vehicles],
                    'drop_details': [v[1]['drop_details'] for v in sorted_vehicles]
                })
            }
            print(f"DEBUG: Chart data prepared with {len(sorted_vehicles)} vehicles, showing page {page} of {total_pages}")
        else:
            context['error'] = 'Failed to fetch SOC jumps and drops data'
            print("DEBUG: No data fetched")
    
    except Exception as e:
        logger.error(f"Error in soc_jumps_drops_report view: {str(e)}")
        context['error'] = "An error occurred while fetching data."
    
    return render(request, 'reports/soc_jumps_and_drops.html', context)
