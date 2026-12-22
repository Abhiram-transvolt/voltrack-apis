from dashboard.spv_registry import derived, SPV_REGISTRY
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from reports.services.voltage_differential_service import (
    fetch_voltage_full_day,
    fetch_voltage_full_day_unified,
    fetch_voltage_differentials,
)
from datetime import datetime, timedelta
import logging
from dashboard.vendor_spv_list import VENDOR_SPV_LIST

logger = logging.getLogger(__name__)

# Projects that have cell-wise data available via unified API
UNIFIED_PROJECTS = derived(lambda: {spv for spv, c in SPV_REGISTRY.items() if c.voltage_source == 'unified'})
# Projects that have cell-wise data available via raw-parsed API
RAW_PARSED_PROJECTS = derived(lambda: {spv for spv, c in SPV_REGISTRY.items() if c.voltage_source == 'raw_parsed'})
# Projects where cell-wise data is not yet available
from reports.views.voltage_differential_report import is_coming_soon


def _fetch_fullday_pages(spv, vendor, reg, date):
    """Fetch all paginated full-day rows using the correct endpoint for the SPV."""
    use_unified = spv in UNIFIED_PROJECTS
    # print(f"Fetching full-day data for SPV: {spv}, vendor: {vendor}, reg: {reg}, date: {date}, using unified API: {use_unified}")
    fetch_fn = fetch_voltage_full_day_unified if use_unified else fetch_voltage_full_day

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
        # This endpoint's pagination block uses `has_more`, not `has_next`
        # (unlike the differential-summary endpoint in _fetch_history below).
        # Reading `has_next` here always defaulted to False and silently
        # truncated every full-day fetch to its first page.
        if 'has_more' in pagination:
            has_next = pagination.get('has_more', False)
        else:
            has_next = pagination.get('has_next', False)
        cursor     = pagination.get('next_cursor') or None
        print(f"Fetched {len(batch)} rows for date {date}, cursor: {cursor}, has_next: {has_next}")
        for row in batch:
            # Normalise gps_time to seconds — unified API returns milliseconds
            # (13-digit), raw-parsed returns seconds (10-digit). The JS chart
            # does `gps_time * 1000` so we must always hand it seconds.
            try:
                gps_ts = int(row.get('gps_time') or 0)
                if gps_ts > 1_000_000_000_000:   # >1e12 → milliseconds
                    gps_ts = gps_ts // 1000
            except (TypeError, ValueError):
                gps_ts = None

            rows.append({
                'gps_time':        gps_ts,
                'a_max_cell_volt': row.get('a_max_cell_volt'),
                'a_min_cell_volt': row.get('a_min_cell_volt'),
                'b_max_cell_volt': row.get('b_max_cell_volt'),
                'b_min_cell_volt': row.get('b_min_cell_volt'),
                'c_max_cell_volt': row.get('c_max_cell_volt'),
                'c_min_cell_volt': row.get('c_min_cell_volt'),
            })
        if not has_next or not cursor:
            has_next = False
    return rows


def _fetch_history(spv, vendor, reg, date):
    """Fetch 7-day differential history and return merged per-date records."""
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
        hr = fetch_voltage_differentials(**hp)
        if not hr:
            break
        h_batch    = hr.get('data', []) if isinstance(hr, dict) else (hr if isinstance(hr, list) else [])
        h_pag      = hr.get('pagination', {}) if isinstance(hr, dict) else {}
        has_next   = h_pag.get('has_next', False)
        cursor     = h_pag.get('next_cursor') or None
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
def voltage_fullday_api(request):
    reg  = request.GET.get('registration_number', '').strip()
    date = request.GET.get('date', '').strip()
    spv  = request.session.get('selected_project', '')

    if not reg or not date or not spv:
        return JsonResponse({'error': 'Missing parameters'}, status=400)

    spv_upper = spv.upper()
    vendor    = VENDOR_SPV_LIST.get(spv, [None])[0]

    # Projects with no cell-wise data yet
    if is_coming_soon(spv_upper):
        return JsonResponse({'coming_soon': True})

    fullday_rows = _fetch_fullday_pages(spv, vendor, reg, date)
    history      = _fetch_history(spv, vendor, reg, date)

    return JsonResponse({'fullday': fullday_rows, 'history': history})
