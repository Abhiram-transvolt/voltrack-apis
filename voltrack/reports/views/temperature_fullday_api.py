from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from reports.services.high_temperature_differential_service import (
    fetch_temperature_full_day,
    fetch_temperature_full_day_unified,
    fetch_temperature_differentials,
)
from datetime import datetime, timedelta
import logging
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from dashboard.spv_registry import derived, SPV_REGISTRY

logger = logging.getLogger(__name__)

UNIFIED_PROJECTS = derived(lambda: {spv for spv, c in SPV_REGISTRY.items() if c.temperature_source == 'unified'})
RAW_PARSED_PROJECTS = derived(lambda: {spv for spv, c in SPV_REGISTRY.items() if c.temperature_source == 'raw_parsed'})
COMING_SOON_PROJECTS = derived(lambda: {spv for spv, c in SPV_REGISTRY.items() if c.temperature_source is None})


def _fetch_temp_fullday_pages(spv, vendor, reg, date):
    use_unified = spv in UNIFIED_PROJECTS
    fetch_fn = fetch_temperature_full_day_unified if use_unified else fetch_temperature_full_day

    rows = []
    cursor = None
    has_next = True
    while has_next:
        p = {
            'spv': spv,
            'registration_number': reg,
            'start_date': date,
            'end_date': date,
            'limit': 5000,
            'vendor': vendor,
        }
        if cursor:
            p['cursor'] = cursor
        resp = fetch_fn(**p)
        if not resp:
            break
        batch      = resp.get('data', []) if isinstance(resp, dict) else (resp if isinstance(resp, list) else [])
        pagination = resp.get('pagination', {}) if isinstance(resp, dict) else {}
        has_next   = pagination.get('has_next', False)
        cursor     = pagination.get('next_cursor') or None
        for row in batch:
            try:
                gps_ts = int(row.get('gps_time') or 0)
                if gps_ts > 1_000_000_000_000:
                    gps_ts = gps_ts // 1000
            except (TypeError, ValueError):
                gps_ts = None
            rows.append({
                'gps_time':                   gps_ts,
                'a_cell_temperature_highest':  row.get('a_cell_temperature_highest'),
                'a_cell_temperature_lowest':   row.get('a_cell_temperature_lowest'),
                'b_cell_temperature_highest':  row.get('b_cell_temperature_highest'),
                'b_cell_temperature_lowest':   row.get('b_cell_temperature_lowest'),
                'c_cell_temperature_highest':  row.get('c_cell_temperature_highest'),
                'c_cell_temperature_lowest':   row.get('c_cell_temperature_lowest'),
            })
        if not has_next or not cursor:
            has_next = False
    return rows


def _fetch_temp_history(spv, vendor, reg, date):
    try:
        end_d   = datetime.strptime(date, '%Y-%m-%d')
        start_d = end_d - timedelta(days=6)
        start_7d = start_d.strftime('%Y-%m-%d')
    except ValueError:
        start_7d = date

    hist_raw = []
    cursor   = None
    has_next = True
    while has_next:
        hp = {
            'spv': spv,
            'registration_number': reg,
            'start_date': start_7d,
            'end_date': date,
            'limit': 500,
            'vendor': vendor,
        }
        if cursor:
            hp['cursor'] = cursor
        hr = fetch_temperature_differentials(**hp)
        if not hr:
            break
        h_batch  = hr.get('data', []) if isinstance(hr, dict) else (hr if isinstance(hr, list) else [])
        h_pag    = hr.get('pagination', {}) if isinstance(hr, dict) else {}
        has_next = h_pag.get('has_next', False)
        cursor   = h_pag.get('next_cursor') or None
        hist_raw.extend(h_batch)
        if not has_next or not cursor:
            has_next = False

    date_map: dict = {}
    for rec in hist_raw:
        dt = rec.get('dt') or rec.get('date') or rec.get('record_date') or ''
        if dt not in date_map:
            date_map[dt] = {
                'dt':          dt,
                'pack_a_diff': float(rec.get('pack_a_diff') or 0),
                'pack_b_diff': float(rec.get('pack_b_diff') or 0),
                'pack_c_diff': float(rec.get('pack_c_diff') or 0),
            }
        else:
            for p in ['a', 'b', 'c']:
                v = float(rec.get(f'pack_{p}_diff') or 0)
                if v > date_map[dt][f'pack_{p}_diff']:
                    date_map[dt][f'pack_{p}_diff'] = v

    return sorted(date_map.values(), key=lambda r: r['dt'])


@login_required
def temperature_fullday_api(request):
    reg  = request.GET.get('registration_number', '').strip()
    date = request.GET.get('date', '').strip()
    spv  = request.session.get('selected_project', '')

    if not reg or not date or not spv:
        return JsonResponse({'error': 'Missing parameters'}, status=400)

    spv_upper = spv.upper()
    vendor    = VENDOR_SPV_LIST.get(spv, [None])[0]

    if spv_upper in COMING_SOON_PROJECTS:
        return JsonResponse({'coming_soon': True})

    fullday_rows = _fetch_temp_fullday_pages(spv, vendor, reg, date)
    history      = _fetch_temp_history(spv, vendor, reg, date)

    return JsonResponse({'fullday': fullday_rows, 'history': history})
