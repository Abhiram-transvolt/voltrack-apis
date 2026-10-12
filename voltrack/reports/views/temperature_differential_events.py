from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from reports.services.high_temperature_differential_service import (
    fetch_temperature_differentials
)
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
import logging
import json
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

TEMP_DIFF_THRESHOLD = 4.0


def _any_pack_over_threshold(record):
    a = float(record.get('pack_a_diff') or 0)
    b = float(record.get('pack_b_diff') or 0)
    c = float(record.get('pack_c_diff') or 0)
    return a >= TEMP_DIFF_THRESHOLD or b >= TEMP_DIFF_THRESHOLD or c >= TEMP_DIFF_THRESHOLD


def _merge_vehicle_days(records):
    """Collapse raw records to one row per (vehicle, date).

    For each pack the record with the highest diff wins, together with that
    pack's highest/lowest temperature and diff time, so a vehicle counts at
    most once per day no matter how many raw events the API returned.
    """
    merged = {}
    for rec in records:
        key = (rec.get('registration_number', 'Unknown'), rec.get('dt') or '')
        existing = merged.get(key)
        if existing is None:
            merged[key] = dict(rec)
            continue
        for p in ('a', 'b', 'c'):
            new_diff = float(rec.get(f'pack_{p}_diff') or 0)
            if new_diff > float(existing.get(f'pack_{p}_diff') or 0):
                for f in ('diff', 'highest_temp', 'lowest_temp', 'diff_time'):
                    name = f'pack_{p}_{f}'
                    existing[name] = rec.get(name)
    return sorted(merged.values(), key=lambda r: (r.get('dt', ''), r.get('registration_number', '')), reverse=True)


def _build_table_record(r):
    a_diff = float(r.get('pack_a_diff') or 0)
    b_diff = float(r.get('pack_b_diff') or 0)
    c_diff = float(r.get('pack_c_diff') or 0)
    max_diff = max(a_diff, b_diff, c_diff)
    if a_diff == max_diff:
        max_pack = 'A'
    elif b_diff == max_diff:
        max_pack = 'B'
    else:
        max_pack = 'C'

    a_dt = r.get('pack_a_diff_time') or ''
    b_dt = r.get('pack_b_diff_time') or ''
    c_dt = r.get('pack_c_diff_time') or ''
    max_dt = a_dt if max_pack == 'A' else (b_dt if max_pack == 'B' else c_dt)
    dtime = max_dt[11:19] if len(max_dt) > 10 else ''

    return {
        'reg':    r.get('registration_number', ''),
        'dt':     r.get('dt', ''),
        'pack':   max_pack,
        'amax':   r.get('pack_a_highest_temp'),
        'amin':   r.get('pack_a_lowest_temp'),
        'adiff':  a_diff,
        'adt':    a_dt,
        'bmax':   r.get('pack_b_highest_temp'),
        'bmin':   r.get('pack_b_lowest_temp'),
        'bdiff':  b_diff,
        'bdt':    b_dt,
        'cmax':   r.get('pack_c_highest_temp'),
        'cmin':   r.get('pack_c_lowest_temp'),
        'cdiff':  c_diff,
        'cdt':    c_dt,
        'maxdiff': max_diff,
        'dtime':  dtime,
    }


@login_required
def temperature_differential_report(request):
    selected_project = request.session.get("selected_project")

    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

    vehicle_search = request.GET.get('vehicle_search', '')
    start_date = request.GET.get('start_date', yesterday)
    end_date   = request.GET.get('end_date', yesterday)

    is_single_day = (start_date == end_date)

    context = {
        'filter_params': {
            'vehicle_search': vehicle_search,
            'start_date': start_date,
            'end_date':   end_date,
        },
        'selected_project':       selected_project,
        'summary':                {},
        'is_single_day':          is_single_day,
        'threshold':              TEMP_DIFF_THRESHOLD,
        'all_table_records_json': '[]',
    }

    if selected_project:
        try:
            all_records = []
            next_cursor = None
            has_next    = True

            while has_next:
                params = {'spv': selected_project}
                vendors = VENDOR_SPV_LIST.get(selected_project, [])
                if vendors:
                    params['vendor'] = vendors[0]
                if vehicle_search:
                    params['registration_number'] = vehicle_search
                if start_date:
                    params['start_date'] = start_date
                if end_date:
                    params['end_date'] = end_date
                if next_cursor:
                    params['cursor'] = next_cursor

                api_response = fetch_temperature_differentials(**params)

                if api_response:
                    if isinstance(api_response, dict):
                        records_batch = api_response.get('data', [])
                        pagination    = api_response.get('pagination', {})
                        has_next      = pagination.get('has_next', False)
                        next_cursor   = pagination.get('next_cursor', None)
                    elif isinstance(api_response, list):
                        records_batch = api_response
                        has_next      = False
                    else:
                        records_batch = []
                        has_next      = False
                    all_records.extend(records_batch)
                    if not has_next or not next_cursor:
                        has_next = False
                else:
                    has_next = False

            # One row per vehicle per day (see _merge_vehicle_days)
            all_records = _merge_vehicle_days(all_records)
            total_records = len(all_records)

            high_diff_vehicle_set = set(
                r.get('registration_number') for r in all_records
                if _any_pack_over_threshold(r)
            )
            vehicles_count = len(set(r.get('registration_number') for r in all_records))

            context['summary'] = {
                'total_records':     total_records,
                'high_diff_vehicles': len(high_diff_vehicle_set),
                'vehicles_affected': vehicles_count,
            }

            # Build flat records for client-side table rendering
            table_records = [_build_table_record(r) for r in all_records]
            context['all_table_records_json'] = json.dumps(table_records)

            # ── Chart data ──────────────────────────────────────────────────
            if is_single_day:
                crossing = [r for r in all_records if _any_pack_over_threshold(r)]
                crossing.sort(key=lambda r: max(
                    float(r.get('pack_a_diff') or 0),
                    float(r.get('pack_b_diff') or 0),
                    float(r.get('pack_c_diff') or 0),
                ), reverse=True)
                chart_json = {
                    'type':         'single_day',
                    'vehicles':     [r.get('registration_number', '') for r in crossing],
                    'pack_a_diffs': [float(r.get('pack_a_diff') or 0) for r in crossing],
                    'pack_b_diffs': [float(r.get('pack_b_diff') or 0) for r in crossing],
                    'pack_c_diffs': [float(r.get('pack_c_diff') or 0) for r in crossing],
                    'threshold':    TEMP_DIFF_THRESHOLD,
                }
                context['chart_data'] = {
                    'vehicles': chart_json['vehicles'],
                    'json':     json.dumps(chart_json),
                }

            elif vehicle_search:
                # Single vehicle, multi-day → per-date aggregation
                date_data: dict = {}
                for r in all_records:
                    dt = r.get('dt', '')
                    if dt not in date_data:
                        date_data[dt] = {'a': 0.0, 'b': 0.0, 'c': 0.0}
                    date_data[dt]['a'] = max(date_data[dt]['a'], float(r.get('pack_a_diff') or 0))
                    date_data[dt]['b'] = max(date_data[dt]['b'], float(r.get('pack_b_diff') or 0))
                    date_data[dt]['c'] = max(date_data[dt]['c'], float(r.get('pack_c_diff') or 0))
                sorted_dates = sorted(date_data.keys())
                chart_json = {
                    'type':         'vehicle_day',
                    'vehicle':      vehicle_search,
                    'vehicles':     sorted_dates,  # template uses this for the "has chart" check
                    'dates':        sorted_dates,
                    'pack_a_diffs': [date_data[d]['a'] for d in sorted_dates],
                    'pack_b_diffs': [date_data[d]['b'] for d in sorted_dates],
                    'pack_c_diffs': [date_data[d]['c'] for d in sorted_dates],
                    'threshold':    TEMP_DIFF_THRESHOLD,
                }
                context['chart_data'] = {
                    'vehicles': sorted_dates,
                    'json':     json.dumps(chart_json),
                }

            else:
                # Multi-day, multiple vehicles → number of days each vehicle crossed the threshold
                vehicle_freq: dict = {}
                for record in all_records:
                    reg = record.get('registration_number', 'Unknown')
                    if _any_pack_over_threshold(record):
                        vehicle_freq[reg] = vehicle_freq.get(reg, 0) + 1
                sorted_vehicles = sorted(vehicle_freq.items(), key=lambda x: (-x[1], x[0]))
                chart_json = {
                    'type':        'multi_day',
                    'vehicles':    [v[0] for v in sorted_vehicles],
                    'frequencies': [v[1] for v in sorted_vehicles],
                    'threshold':   TEMP_DIFF_THRESHOLD,
                }
                context['chart_data'] = {
                    'vehicles': chart_json['vehicles'],
                    'json':     json.dumps(chart_json),
                }

        except Exception as e:
            logger.error(f"Error in temperature_differential_report view: {str(e)}")
            context['error'] = "An error occurred while fetching data."

    return render(request, 'reports/temperature_differential_reports.html', context)
