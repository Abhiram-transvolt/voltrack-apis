from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import HttpResponse
from reports.services.high_temperature_events_service import (
    fetch_high_temperature_events
)
import hashlib
import re
import logging
import json
import csv
from collections import namedtuple
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

# The API returns 200 rows per call by default, which meant ~7 sequential calls (about 16 s)
# for a month of data. It accepts a larger page; 5000 is rejected, so stay well under that.
API_PAGE_SIZE = 2000
# How long a fetched result is reused, so paging / filtering / CSV don't call the API again.
RECORDS_CACHE_SECONDS = 300
# Larger result sets are served but not cached: one key can otherwise hold several MB of the
# shared Redis (about 0.7 KB per record).
CACHE_MAX_RECORDS = 10000
# Upper bound on API pages per request (2000 rows each), so a pagination bug in the API that
# keeps handing back a next page cannot hold a worker until gunicorn kills it.
MAX_PAGES = 50

FetchResult = namedtuple('FetchResult', 'records complete')


def _normalise_search(value):
    """Registration numbers are upper-case; 'mh12', 'MH12' and 'MH12 ' are one search."""
    return (value or '').strip().upper()


def _positive_int(value, default=1):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 1 else default


def _records_cache_key(project, vehicle_search, start_date, end_date):
    raw = '|'.join(str(x or '') for x in (project, vehicle_search, start_date, end_date))
    return 'hte:records:' + hashlib.md5(raw.encode('utf-8'), usedforsecurity=False).hexdigest()


class ApiUnavailable(Exception):
    """The records API did not answer (error or timeout)."""


def _fetch_all_records(project, vehicle_search, start_date, end_date, strict=False):
    """Every API record for the project/range, following the API's cursor pagination.

    Returns FetchResult(records, complete). complete is False when a page failed or the
    pagination guard tripped, so the caller can say the results may be incomplete.
    With strict=True that case raises ApiUnavailable instead (the download uses this so a
    failure is never delivered as a short file).

    Only a complete result is cached (and only if it is not huge), so an API error can never
    be served back as "no data". Cache problems fall back to the API.
    """
    vehicle_search = _normalise_search(vehicle_search)
    key = _records_cache_key(project, vehicle_search, start_date, end_date)
    try:
        cached = cache.get(key)
        if cached is not None:
            return FetchResult(cached, True)
    except Exception as exc:
        logger.warning("High temp events cache read failed: %s", exc)

    records = []
    complete = True
    next_cursor = None
    seen_cursors = set()
    for _page in range(MAX_PAGES):
        params = {'spv': project, 'limit': API_PAGE_SIZE}
        if vehicle_search:
            params['registration_number'] = vehicle_search
        if start_date:
            params['start_date'] = start_date
        if end_date:
            params['end_date'] = end_date
        if next_cursor:
            params['cursor'] = next_cursor

        api_response = fetch_high_temperature_events(**params)
        if api_response is None:  # the service returns None when the request failed
            complete = False
            break

        if isinstance(api_response, dict):
            batch = api_response.get('data', [])
            pagination = api_response.get('pagination', {})
            next_cursor = pagination.get('next_cursor')
            has_next = bool(pagination.get('has_next')) and bool(next_cursor)
        elif isinstance(api_response, list):
            batch, has_next = api_response, False
        else:
            batch, has_next = [], False

        records.extend(batch)
        if not has_next:
            break
        if next_cursor in seen_cursors:  # the API handed back a page we already have
            logger.error("High temp events: repeated pagination cursor, stopping (project=%s)", project)
            complete = False
            break
        seen_cursors.add(next_cursor)
    else:
        logger.error("High temp events: more than %s pages, stopping (project=%s)", MAX_PAGES, project)
        complete = False

    if not complete and strict:
        raise ApiUnavailable()

    if complete and len(records) <= CACHE_MAX_RECORDS:
        try:
            cache.set(key, records, RECORDS_CACHE_SECONDS)
        except Exception as exc:
            logger.warning("High temp events cache write failed: %s", exc)
    return FetchResult(records, complete)


def _max_temp(record):
    try:
        return float(record.get('max_temperature'))
    except (TypeError, ValueError):
        return float('-inf')


def _format_event_time(value):
    """'2026-11-14 22:53:47.000' -> '14 Nov 2026, 10:53 PM'. Unparseable values are returned as-is."""
    if value in (None, ''):
        return None
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return text
    if dt.tzinfo is not None:
        dt = dt.astimezone(ZoneInfo('Asia/Kolkata'))  # '...Z' is UTC; show IST like the rest of the app
    hour12 = dt.hour % 12 or 12
    return f"{dt.day} {dt:%b %Y}, {hour12}:{dt:%M} {'AM' if dt.hour < 12 else 'PM'}"


HIGH_TEMP_STATUSES = frozenset({'WARNING', 'SEVERE', 'CRITICAL'})


def _high_records(records):
    """High-temperature events, one row per (vehicle, day): if the API returns several, keep the hottest."""
    hottest = {}
    for r in records:
        if not _is_high_event(r):
            continue
        key = (r.get('registration_number'), r.get('dt'))
        if key not in hottest or _max_temp(r) > _max_temp(hottest[key]):
            hottest[key] = r
    return list(hottest.values())


_SEARCH_FIELDS = (
    'registration_number', 'status', 'dt', 'max_temperature', 'min_temperature',
    'max_temp_pack_a', 'max_temp_pack_b', 'max_temp_pack_c', 'max_temp_time',
    'high_temp_readings_count', 'high_temp_duration',
)


def _matches_search(record, terms):
    """Every whitespace-separated term must appear in some column of the row (case-insensitive)."""
    haystack = ' '.join(str(record.get(f, '')) for f in _SEARCH_FIELDS)
    haystack += ' ' + str(_format_event_time(record.get('max_temp_time')) or '')
    haystack = haystack.lower()
    return all(t in haystack for t in terms)


# Sortable columns: query-string key -> (record field, kind)
SORT_COLUMNS = {
    'vehicle': ('registration_number', 'text'),
    'max': ('max_temperature', 'number'),
    'min': ('min_temperature', 'number'),
    'pack_a': ('max_temp_pack_a', 'number'),
    'pack_b': ('max_temp_pack_b', 'number'),
    'pack_c': ('max_temp_pack_c', 'number'),
    'time': ('max_temp_time', 'text'),
    'status': ('status', 'text'),
    'duration': ('high_temp_duration', 'duration'),
    'date': ('dt', 'text'),
}


def _sort_value(record, column):
    field, kind = SORT_COLUMNS[column]
    raw = record.get(field)
    if kind == 'duration':
        return _duration_minutes(raw)
    if kind == 'number':
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None
    text = str(raw or '').strip().casefold()
    # "MH12AB2" sorts before "MH12AB10": compare digit runs as numbers
    return [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', text)] if text else None


def _sort_records(rows, column, direction):
    """Sort the whole result set by a column. Rows with no value always go last, either way."""
    if column not in SORT_COLUMNS:
        return rows
    keyed = [(_sort_value(r, column), r) for r in rows]
    present = [kr for kr in keyed if kr[0] is not None]
    blank = [kr[1] for kr in keyed if kr[0] is None]
    present.sort(key=lambda kr: kr[0], reverse=(direction == 'desc'))
    return [kr[1] for kr in present] + blank


def _table_filters(params):
    """The filters above the table, read from a query string. Shared by the page and the CSV download."""
    table_min_temp = params.get('table_min_temp', '').strip()
    try:
        min_temp_value = float(table_min_temp) if table_min_temp else None
    except ValueError:
        min_temp_value, table_min_temp = None, ''
    return {
        'temp_filter': 'high' if params.get('temp_filter') == 'high' else '',
        'table_vehicle': params.get('table_vehicle', '').strip(),
        'table_status': params.get('table_status', '').strip(),
        'table_search': ' '.join(params.get('table_search', '').split()),
        'table_min_temp': table_min_temp,
        'min_temp_value': min_temp_value,
        # Column sort (applied to every page). No sort given = highest Max Temp first.
        'sort': params.get('sort', '') if params.get('sort', '') in SORT_COLUMNS else '',
        'dir': 'desc' if params.get('dir') == 'desc' else 'asc',
    }


def _apply_table_filters(all_records, high_records, f):
    """Apply the table filters to the whole result set (before pagination), highest Max Temp first.

    Returns (status_options, rows). status_options lists the statuses present after the KPI
    ("high only") filter, so the dropdown matches what that view can show.
    """
    # KPI card filter: only high temperature records
    rows = sorted(high_records, key=_max_temp, reverse=True) if f['temp_filter'] == 'high' else list(all_records)
    status_options = sorted({r.get('status') for r in rows if r.get('status')})
    if f['table_vehicle']:
        needle = f['table_vehicle'].lower()
        rows = [r for r in rows if needle in str(r.get('registration_number', '')).lower()]
    if f['table_status']:
        rows = [r for r in rows if r.get('status') == f['table_status']]
    if f['min_temp_value'] is not None:
        rows = [r for r in rows if _max_temp(r) >= f['min_temp_value']]
    if f['table_search']:
        terms = f['table_search'].lower().split()
        rows = [r for r in rows if _matches_search(r, terms)]
    # Highest Max Temp first (records with no temperature go last), then the chosen column on top
    rows = sorted(rows, key=_max_temp, reverse=True)
    if f['sort']:
        rows = _sort_records(rows, f['sort'], f['dir'])
    return status_options, rows


def _is_high_event(record):
    """A high-temperature day is one the API flags as overheating (WARNING/SEVERE/CRITICAL).

    Other statuses (NORMAL, NO_DATA, UNKNOWN, ...) are not overheating. Records without a
    status fall back to the API's own reading count. No temperature threshold of our own is
    applied on top of the API response.
    """
    status = str(record.get('status') or '').strip().upper()
    if status:
        return status in HIGH_TEMP_STATUSES
    try:
        return float(record.get('high_temp_readings_count') or 0) > 0
    except (TypeError, ValueError):
        return False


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
    logger.debug("high temp events: selected_project=%s", selected_project)

    # Calculate yesterday's date for defaults
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    
    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', yesterday)
    end_date = request.GET.get('end_date', yesterday)
    filters = _table_filters(request.GET)
    temp_filter = filters['temp_filter']
    table_vehicle, table_status = filters['table_vehicle'], filters['table_status']
    table_search, table_min_temp = filters['table_search'], filters['table_min_temp']
    page = _positive_int(request.GET.get('page'))
    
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
            'table_search': table_search,
            'table_min_temp': table_min_temp
        },
        'selected_project': selected_project,
        'page': page,
        'items_per_page': items_per_page,
        'total_records': 0,
        'total_pages': 0,
        'summary': {},
        'sort_state': {'key': filters['sort'] or 'max', 'dir': filters['dir'] if filters['sort'] else 'desc'},
    }
    
    if selected_project:
        try:
            fetched = _fetch_all_records(selected_project, vehicle_search, start_date, end_date)
            all_records = fetched.records
            context['partial_data'] = not fetched.complete

            high_records = _high_records(all_records)

            summary_total_records = len(all_records)
            summary_vehicles = len(set(r.get('registration_number') for r in all_records))
            summary_high_vehicles = len(set(r.get('registration_number') for r in high_records))

            # Filters above the table apply to every page, not just the one on screen.
            context['status_options'], all_records = _apply_table_filters(all_records, high_records, filters)

            extra = {k: v for k, v in (
                ('temp_filter', temp_filter), ('table_vehicle', table_vehicle),
                ('table_status', table_status), ('table_search', table_search),
                ('table_min_temp', table_min_temp), ('sort', filters['sort']),
                ('dir', filters['dir'] if filters['sort'] else '')) if v}
            context['sort_state'] = {'key': filters['sort'] or 'max',
                                     'dir': filters['dir'] if filters['sort'] else 'desc'}
            context['extra_qs'] = ('&' + urlencode(extra)) if extra else ''
            context['table_filtered'] = bool(table_vehicle or table_status or table_search or filters['min_temp_value'] is not None)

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
                {
                    **r,
                    'high_temp_duration_min': _duration_minutes(r.get('high_temp_duration')),
                    'max_temp_time_display': _format_event_time(r.get('max_temp_time')),
                    'is_high_event': _is_high_event(r),
                }
                for r in all_records[start_idx:end_idx]
            ]
            context['records'] = paginated_records
            
            context['summary'] = {
                'total_records': summary_total_records,
                'high_temp_vehicles': summary_high_vehicles,
                'vehicles_affected': summary_vehicles,
            }

            # Chart (multi-day ranges only): number of distinct days each vehicle was
            # flagged by the API as a high temp event.
            vehicle_days = {}
            for record in high_records:
                reg_number = record.get('registration_number') or 'Unknown'
                vehicle_days.setdefault(reg_number, set()).add(record.get('dt'))
            sorted_vehicles = sorted(
                ((reg, len(days)) for reg, days in vehicle_days.items()),
                key=lambda x: x[1], reverse=True,
            )

            if sorted_vehicles and start_date != end_date:
                context['chart_data'] = {
                    'vehicles': [v[0] for v in sorted_vehicles],
                    'high_temps': [v[1] for v in sorted_vehicles],
                    'json': json.dumps({
                        'vehicles': [v[0] for v in sorted_vehicles],
                        'high_temps': [v[1] for v in sorted_vehicles]
                    })
                }
            
            logger.debug("high temp events: total=%s page=%s/%s chart vehicles=%s",
                         total_records, page, total_pages, len(sorted_vehicles))
        
        except Exception as e:
            logger.error(f"Error in high_temperature_events_report view: {str(e)}")
            context['error'] = "An error occurred while fetching data."
    
    return render(request, 'reports/high_temperature_events_report.html', context)


@login_required
def high_temperature_events_download_csv(request):
    """Return the high temperature events for the selected date range as a CSV file, honouring the table filters."""
    selected_project = request.session.get("selected_project")
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', yesterday)
    end_date = request.GET.get('end_date', yesterday)
    filters = _table_filters(request.GET)
    filtered = any(filters[k] for k in ('temp_filter', 'table_vehicle', 'table_status', 'table_search')) \
        or filters['min_temp_value'] is not None
    ordered = bool(filters['sort'])

    def _message(text, status):
        return HttpResponse(text, status=status, content_type='text/plain; charset=utf-8')

    if not selected_project:
        return _message("Please select a project first.", 400)

    try:
        all_records = _fetch_all_records(
            selected_project, vehicle_search, start_date, end_date, strict=True
        ).records
    except ApiUnavailable:
        logger.error("High temp events CSV: records API did not respond")
        return _message("We couldn't fetch the data from the server. Please try again in a moment.", 502)
    except Exception as e:
        logger.error(f"Error fetching data for CSV export: {str(e)}")
        return _message("Something went wrong while preparing the file. Please try again.", 500)

    if not all_records:
        return _message("No records were found for the selected date range, so there is nothing to download.", 404)

    # The file holds exactly the rows the table shows, with its filters and sort applied, on every page.
    if filtered or ordered:
        _, all_records = _apply_table_filters(all_records, _high_records(all_records), filters)
        if filtered and not all_records:
            return _message("No records match the current table filters, so there is nothing to download.", 404)

    filename = f"high_temperature_events_{selected_project or 'export'}_{start_date}_to_{end_date}{'_filtered' if filtered else ''}.csv"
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
