from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from reports.services.voltage_differential_service import fetch_voltage_differentials
import logging
import json
from datetime import datetime, timedelta
from dashboard.spv_registry import derived, projects_where, projects_with

logger = logging.getLogger(__name__)

# Cell-level voltage data is reported only for these fleets; every other project
# gets the "Coming Soon" card. Keep in sync with voltage_fullday_api.
CELL_DATA_PROJECTS = derived(lambda: projects_with('cell_voltage'))
# These fleets report packs A and B only, so the page says pack C is missing.
NO_PACK_C_PROJECTS = derived(lambda: projects_where('missing_pack_c'))


def is_coming_soon(project):
    return (project or '').upper() not in CELL_DATA_PROJECTS


@login_required
def voltage_differential_report(request):
    selected_project = request.session.get("selected_project")

    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

    vehicle_search = request.GET.get('vehicle_search', '')
    start_date     = request.GET.get('start_date', yesterday)
    end_date       = request.GET.get('end_date', yesterday)
    page           = int(request.GET.get('page', 1))

    items_per_page = 50
    is_single_day  = bool(start_date) and start_date == end_date

    context = {
        'records': [],
        'filter_params': {
            'vehicle_search': vehicle_search,
            'start_date': start_date,
            'end_date': end_date,
        },
        'selected_project': selected_project,
        'page': page,
        'items_per_page': items_per_page,
        'total_pages': 0,
        'summary': {},
        'is_single_day': is_single_day,
    }

    if not selected_project:
        return render(request, 'reports/voltage_differential_report.html', context)

    if is_coming_soon(selected_project):
        context['coming_soon'] = True
        return render(request, 'reports/voltage_differential_report.html', context)

    context['pack_c_unavailable'] = selected_project.upper() in NO_PACK_C_PROJECTS

    try:
        # ── 1. Fetch all pages from the cursor-paginated API ────────────
        all_raw = []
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
            params['limit'] = 500

            response = fetch_voltage_differentials(**params)
            # print("RESPONSE IS ",response)

            if response:
                if isinstance(response, dict):
                    batch      = response.get('data', [])
                    pagination = response.get('pagination', {})
                    has_next   = pagination.get('has_next', False)
                    next_cursor = pagination.get('next_cursor', None)
                elif isinstance(response, list):
                    batch    = response
                    has_next = False
                else:
                    batch    = []
                    has_next = False

                all_raw.extend(batch)

                if not has_next or not next_cursor:
                    has_next = False
            else:
                has_next = False

        # ── 2. Merge up to 3 API records per (vehicle, date) into one row ────
        # Each raw record has max_imbalance_pack = 'a'/'b'/'c'.
        # We track per-pack diff, cell voltages, count, and diff_time separately.
        vehicle_day_map: dict = {}

        for rec in all_raw:
            reg       = rec.get('registration_number', 'Unknown')
            dt        = rec.get('dt') or rec.get('date') or rec.get('record_date') or ''
            key       = (reg, dt)
            pack      = (rec.get('max_imbalance_pack') or '').lower()
            count     = float(rec.get('high_diff_count') or 0)
            diff_time = rec.get('diff_time', '') or ''

            if key not in vehicle_day_map:
                vehicle_day_map[key] = {
                    'registration_number':    reg,
                    'dt':                     dt,
                    'pack_a_max_cell_volt':   rec.get('pack_a_max_cell_volt'),
                    'pack_a_min_cell_volt':   rec.get('pack_a_min_cell_volt'),
                    'pack_a_diff':            float(rec.get('pack_a_diff') or 0),
                    'pack_a_diff_time':       diff_time if pack == 'a' else None,
                    'pack_a_high_diff_count': count if pack == 'a' else 0.0,
                    'pack_b_max_cell_volt':   rec.get('pack_b_max_cell_volt'),
                    'pack_b_min_cell_volt':   rec.get('pack_b_min_cell_volt'),
                    'pack_b_diff':            float(rec.get('pack_b_diff') or 0),
                    'pack_b_diff_time':       diff_time if pack == 'b' else None,
                    'pack_b_high_diff_count': count if pack == 'b' else 0.0,
                    'pack_c_max_cell_volt':   rec.get('pack_c_max_cell_volt'),
                    'pack_c_min_cell_volt':   rec.get('pack_c_min_cell_volt'),
                    'pack_c_diff':            float(rec.get('pack_c_diff') or 0),
                    'pack_c_diff_time':       diff_time if pack == 'c' else None,
                    'pack_c_high_diff_count': count if pack == 'c' else 0.0,
                }
            else:
                existing = vehicle_day_map[key]
                # Keep highest diff per pack together with its cell voltages
                for p in ['a', 'b', 'c']:
                    new_diff = float(rec.get(f'pack_{p}_diff') or 0)
                    if new_diff > float(existing.get(f'pack_{p}_diff') or 0):
                        existing[f'pack_{p}_diff']          = new_diff
                        existing[f'pack_{p}_max_cell_volt'] = rec.get(f'pack_{p}_max_cell_volt')
                        existing[f'pack_{p}_min_cell_volt'] = rec.get(f'pack_{p}_min_cell_volt')

                # Keep highest count per pack and its timestamp
                if pack == 'a' and count > existing['pack_a_high_diff_count']:
                    existing['pack_a_high_diff_count'] = count
                    existing['pack_a_diff_time']       = diff_time
                elif pack == 'b' and count > existing['pack_b_high_diff_count']:
                    existing['pack_b_high_diff_count'] = count
                    existing['pack_b_diff_time']       = diff_time
                elif pack == 'c' and count > existing['pack_c_high_diff_count']:
                    existing['pack_c_high_diff_count'] = count
                    existing['pack_c_diff_time']       = diff_time

        for agg in vehicle_day_map.values():
            agg['high_diff_count'] = (
                agg['pack_a_high_diff_count'] +
                agg['pack_b_high_diff_count'] +
                agg['pack_c_high_diff_count']
            )

        dedup_records = sorted(
            vehicle_day_map.values(),
            key=lambda r: (r.get('dt', ''), r.get('registration_number', '')),
            reverse=True,
        )

        if dedup_records:
            # ── 3. Summary cards ─────────────────────────────────────────────
            total_occurrences  = len(dedup_records)
            vehicles_affected  = len({r['registration_number'] for r in dedup_records})
            high_diff_vehicles = len({
                r['registration_number']
                for r in dedup_records
                if float(r.get('high_diff_count') or 0) > 0
            })

            context['summary'] = {
                'total_records':            total_occurrences,
                'high_diff_vehicles':       high_diff_vehicles,
                'vehicles_affected':        vehicles_affected,
                'total_high_diff_readings': total_occurrences,
            }

            # ── 4. Chart data ─────────────────────────────────────────────────
            vehicle_details: dict = {}
            for rec in dedup_records:
                reg = rec.get('registration_number', 'Unknown')
                dt  = rec.get('dt') or ''
                if reg not in vehicle_details:
                    vehicle_details[reg] = []
                vehicle_details[reg].append({
                    'dt':                   dt,
                    'high_diff_count':      rec.get('high_diff_count', 0),
                    'pack_a_diff':          rec.get('pack_a_diff'),
                    'pack_b_diff':          rec.get('pack_b_diff'),
                    'pack_c_diff':          rec.get('pack_c_diff'),
                    'pack_a_max_cell_volt': rec.get('pack_a_max_cell_volt'),
                    'pack_a_min_cell_volt': rec.get('pack_a_min_cell_volt'),
                    'pack_b_max_cell_volt': rec.get('pack_b_max_cell_volt'),
                    'pack_b_min_cell_volt': rec.get('pack_b_min_cell_volt'),
                    'pack_c_max_cell_volt': rec.get('pack_c_max_cell_volt'),
                    'pack_c_min_cell_volt': rec.get('pack_c_min_cell_volt'),
                })

            if is_single_day:
                # x = vehicles, y = pack diffs for that one day
                sorted_items = sorted(
                    vehicle_details.items(),
                    key=lambda kv: max(
                        float(kv[1][0].get('pack_a_diff') or 0),
                        float(kv[1][0].get('pack_b_diff') or 0),
                        float(kv[1][0].get('pack_c_diff') or 0),
                    ) if kv[1] else 0,
                    reverse=True,
                )
                chart_vehicles = [kv[0] for kv in sorted_items]
                chart_pack_a   = [round(float(kv[1][0].get('pack_a_diff') or 0), 4) for kv in sorted_items]
                chart_pack_b   = [round(float(kv[1][0].get('pack_b_diff') or 0), 4) for kv in sorted_items]
                chart_pack_c   = [round(float(kv[1][0].get('pack_c_diff') or 0), 4) for kv in sorted_items]

                context['chart_data'] = {
                    'vehicles':     chart_vehicles,
                    'json':         json.dumps({
                        'type':     'single_day',
                        'vehicles': chart_vehicles,
                        'pack_a':   chart_pack_a,
                        'pack_b':   chart_pack_b,
                        'pack_c':   chart_pack_c,
                    }),
                    'details_json': json.dumps(vehicle_details),
                }

            elif vehicle_search:
                # Single vehicle, multiple days — x = dates, y = pack diffs per date
                sorted_days  = sorted(dedup_records, key=lambda r: r.get('dt', ''))
                chart_dates  = [r['dt'] for r in sorted_days]
                chart_pack_a = [round(float(r.get('pack_a_diff') or 0), 4) for r in sorted_days]
                chart_pack_b = [round(float(r.get('pack_b_diff') or 0), 4) for r in sorted_days]
                chart_pack_c = [round(float(r.get('pack_c_diff') or 0), 4) for r in sorted_days]

                context['chart_data'] = {
                    'vehicles':     chart_dates,
                    'json':         json.dumps({
                        'type':     'vehicle_day',
                        'vehicles': chart_dates,
                        'dates':    chart_dates,
                        'pack_a':   chart_pack_a,
                        'pack_b':   chart_pack_b,
                        'pack_c':   chart_pack_c,
                        'vehicle':  vehicle_search,
                    }),
                    'details_json': json.dumps(vehicle_details),
                }

            else:
                # Multi-vehicle, multiple days — frequency chart
                sorted_items = sorted(
                    vehicle_details.items(),
                    key=lambda kv: len(kv[1]),
                    reverse=True,
                )
                chart_vehicles   = [kv[0] for kv in sorted_items]
                chart_day_counts = [len(kv[1]) for kv in sorted_items]

                context['chart_data'] = {
                    'vehicles': chart_vehicles,
                    'counts':   chart_day_counts,
                    'json':     json.dumps({
                        'type':     'multi_day',
                        'vehicles': chart_vehicles,
                        'counts':   chart_day_counts,
                    }),
                    'details_json': json.dumps(vehicle_details),
                }

            # ── 5. Build table records — one row per (vehicle, date, pack) ────────────
            # For each pack keep only the single worst event (highest pack diff).
            # This gives at most 3 rows per vehicle per date (one per pack A/B/C).
            pack_event_map: dict = {}
            for rec in all_raw:
                reg  = rec.get('registration_number', 'Unknown')
                dt   = rec.get('dt') or rec.get('date') or rec.get('record_date') or ''
                pack = (rec.get('max_imbalance_pack') or '').lower()
                if pack not in ('a', 'b', 'c'):
                    continue
                key      = (reg, dt, pack)
                new_diff = float(rec.get(f'pack_{pack}_diff') or 0)
                if key not in pack_event_map:
                    pack_event_map[key] = rec
                else:
                    if new_diff > float(pack_event_map[key].get(f'pack_{pack}_diff') or 0):
                        pack_event_map[key] = rec

            table_records = []
            for (reg_r, dt_r, pack_r), rec in pack_event_map.items():
                agg = vehicle_day_map.get((reg_r, dt_r), {})
                # max_diff is this record's own highest pack diff (per-record
                # max), not the day-wide max pulled from the merged agg —
                # each of the up-to-3 rows for a vehicle/date should show its
                # own record's max, not the same day-wide value repeated.
                record_max_diff = max(
                    float(rec.get('pack_a_diff') or 0),
                    float(rec.get('pack_b_diff') or 0),
                    float(rec.get('pack_c_diff') or 0),
                )
                table_records.append({
                    'registration_number':    reg_r,
                    'dt':                     dt_r,
                    'max_imbalance_pack':     pack_r.upper(),
                    'diff_time':              rec.get('diff_time') or '',
                    'pack_a_diff_time':       agg.get('pack_a_diff_time') or '',
                    'pack_b_diff_time':       agg.get('pack_b_diff_time') or '',
                    'pack_c_diff_time':       agg.get('pack_c_diff_time') or '',
                    'pack_a_max_cell_volt':   rec.get('pack_a_max_cell_volt'),
                    'pack_a_min_cell_volt':   rec.get('pack_a_min_cell_volt'),
                    'pack_a_diff':            float(rec.get('pack_a_diff') or 0),
                    'pack_b_max_cell_volt':   rec.get('pack_b_max_cell_volt'),
                    'pack_b_min_cell_volt':   rec.get('pack_b_min_cell_volt'),
                    'pack_b_diff':            float(rec.get('pack_b_diff') or 0),
                    'pack_c_max_cell_volt':   rec.get('pack_c_max_cell_volt'),
                    'pack_c_min_cell_volt':   rec.get('pack_c_min_cell_volt'),
                    'pack_c_diff':            float(rec.get('pack_c_diff') or 0),
                    'high_diff_count':        float(rec.get('high_diff_count') or 0),
                    'max_diff':               record_max_diff,
                })

            # Sort AFTER the loop is complete — not inside it
            raw_records = sorted(
                table_records,
                key=lambda r: (
                    r['dt'],
                    r['registration_number'],
                    r['diff_time'],
                    r['max_imbalance_pack'],
                ),
                reverse=True,
            )

            # ── 6. Paginate ───────────────────────────────────────────────────
            table_total = len(raw_records)
            total_pages = (table_total + items_per_page - 1) // items_per_page

            # Clamp page BEFORE computing slice indices
            if total_pages > 0 and page > total_pages:
                page = total_pages

            start_idx = (page - 1) * items_per_page
            end_idx   = start_idx + items_per_page

            context['records']     = raw_records[start_idx:end_idx]
            context['table_total'] = table_total
            context['total_pages'] = total_pages
            context['page']        = page

            def _fn(v):
                try:
                    return round(float(v), 4) if v is not None and v != '' else None
                except (TypeError, ValueError):
                    return None

            context['all_table_records_json'] = json.dumps([{
                'reg':   r['registration_number'],
                'dt':    r['dt'],
                'pack':  r['max_imbalance_pack'],
                'dtime': r['diff_time'],
                'adt':   r.get('pack_a_diff_time') or '',
                'bdt':   r.get('pack_b_diff_time') or '',
                'cdt':   r.get('pack_c_diff_time') or '',
                'amax':  _fn(r.get('pack_a_max_cell_volt')),
                'amin':  _fn(r.get('pack_a_min_cell_volt')),
                'adiff':   _fn(r.get('pack_a_diff')),
                'bmax':    _fn(r.get('pack_b_max_cell_volt')),
                'bmin':    _fn(r.get('pack_b_min_cell_volt')),
                'bdiff':   _fn(r.get('pack_b_diff')),
                'cmax':    _fn(r.get('pack_c_max_cell_volt')),
                'cmin':    _fn(r.get('pack_c_min_cell_volt')),
                'cdiff':   _fn(r.get('pack_c_diff')),
                'maxdiff': _fn(r.get('max_diff')),
            } for r in raw_records])

        else:
            context['summary'] = {
                'total_records':            0,
                'high_diff_vehicles':       0,
                'vehicles_affected':        0,
                'total_high_diff_readings': 0,
            }

    except Exception as e:
        logger.error(f"Error in voltage_differential_report view: {e}", exc_info=True)
        context['error'] = "An error occurred while fetching data."

    return render(request, 'reports/voltage_differential_report.html', context)
