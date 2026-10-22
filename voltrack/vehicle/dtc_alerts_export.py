"""
DTC Alerts day-wise downloads.

Built by a background job (see ``reports.tasks``): every DTC event in the chosen period is
fetched from the events API and written to one workbook. Two flavours:

**Detailed** (per DTC code)
* Summary        one row per vehicle x DTC code (the page's table, plus the total occurrences)
* Day-wise       one row per vehicle x DTC code x day, with that day's occurrence count
* Daily Totals   one row per day across everything in the file

**Summarised** (no DTC code level)
* Vehicle Summary   one row per vehicle: totals, days active, severity split
* Vehicle Day-wise  one row per vehicle x day: total occurrences, distinct codes, severity split
* Daily Totals      one row per day across everything in the file

The job's ``filters`` carry what the page had selected: ``spv``, ``start_date``, ``end_date`` and
optionally ``vehicle_number``, ``dtc_code``, ``severities`` (list) and ``system``.
"""
import io
from collections import defaultdict
from datetime import datetime

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from reports.incidence_tracker import _header_row
from vehicle.service.webhook_Service import fetch_alerts_page
from vehicle.views.vehicle_alerts import IST, _norm_severity, _vendor_for

PAGE_SIZE = 5000
MAX_PAGES = 400          # 2 million events -- a guard against a runaway cursor, far above real use
HIDE_DTC_COL_PROJECTS = {'MBMT', 'UMT'}   # the page hides the DTC column for these
SEVERITY_ORDER = {'Critical': 0, 'High': 1, 'Medium': 2, 'Low': 3}
DETAILED, SUMMARISED = 'detailed', 'summarised'


def _event_time(raw):
    """Event timestamp as an aware IST datetime, or None."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).astimezone(IST)
    except (ValueError, TypeError):
        return None


def fetch_events(filters):
    """Every event for the filters, page by page. Raises RuntimeError if the events API fails."""
    spv = filters.get('spv')
    vendor = _vendor_for(spv)
    events, cursor = [], None
    for _ in range(MAX_PAGES):
        page = fetch_alerts_page(
            vendor=vendor, spv=spv,
            vehicle_number=filters.get('vehicle_number') or None,
            start_date=filters.get('start_date') or None, end_date=filters.get('end_date') or None,
            page_size=PAGE_SIZE, cursor=cursor, dtc_code=filters.get('dtc_code') or None,
        )
        if not page.get('success'):
            raise RuntimeError(f"events API failed: {page.get('error')}")
        events.extend(page.get('results', []))
        if not page.get('has_next') or not page.get('next_cursor'):
            break
        cursor = page['next_cursor']
    return events, vendor


def _wanted(severity, system, filters):
    severities = {'Medium' if s == 'Med' else s for s in (filters.get('severities') or [])}
    if severities and ('Medium' if severity == 'Med' else severity) not in severities:
        return False
    wanted_system = filters.get('system')
    return not wanted_system or wanted_system == 'all' or system == wanted_system


def aggregate(events, vendor, filters):
    """-> (groups, days): per vehicle x DTC, and per vehicle x DTC x day. Events are never double counted."""
    groups, days = {}, {}
    total = 0
    for ev in events:
        severity = _norm_severity(ev.get('severity'), vendor)
        system = ev.get('system') or ''
        if not _wanted(severity, system, filters):
            continue
        when = _event_time(ev.get('event_timestamp'))
        vehicle, code = ev.get('vehicle_number') or '?', ev.get('dtc_code') or '?'
        total += 1

        g = groups.setdefault((vehicle, code), {
            'vehicle': vehicle, 'dtc_code': code, 'description': ev.get('description') or '',
            'severity': severity, 'system': system, 'subsystem': ev.get('subsystem') or '',
            'symptoms': ev.get('symptoms') if isinstance(ev.get('symptoms'), list) else [],
            'causes': ev.get('causes') if isinstance(ev.get('causes'), list) else [],
            'count': 0, 'first': None, 'last': None, 'days': set(),
        })
        g['count'] += 1
        if when:
            g['first'] = when if g['first'] is None or when < g['first'] else g['first']
            g['last'] = when if g['last'] is None or when > g['last'] else g['last']
            g['days'].add(when.date())

        day = when.date() if when else None
        d = days.setdefault((vehicle, code, day), {'group': g, 'day': day, 'count': 0, 'first': None, 'last': None})
        d['count'] += 1
        if when:
            d['first'] = when if d['first'] is None or when < d['first'] else d['first']
            d['last'] = when if d['last'] is None or when > d['last'] else d['last']
    return groups, days, total


def _fmt_dt(when):
    return when.strftime('%d %b %Y %H:%M:%S') if when else ''


def _fmt_time(when):
    return when.strftime('%H:%M:%S') if when else ''


def _write_sheet(wb, title, headers, rows, widths_from_data=True):
    ws = wb.create_sheet(title=title[:31])
    _header_row(ws, 1, headers, height=30)       # same header look as the other downloads
    ws.freeze_panes = 'A2'
    for row in rows:
        ws.append(row)
    sizes = [len(str(h)) for h in headers]
    for row in rows:
        for i, val in enumerate(row):
            sizes[i] = max(sizes[i], len(str(val)) if val is not None else 0)
    for i, size in enumerate(sizes, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(size + 2, 10), 60)
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
    return ws


SEVERITIES = ('Critical', 'High', 'Medium', 'Low')


def _severity_counts(counter):
    return [counter.get(s, 0) for s in SEVERITIES]


def _write_summarised_sheets(wb, groups, days):
    """Vehicle Summary, Vehicle Day-wise and Daily Totals -- totals only, no DTC code rows."""
    per_vehicle = {}
    per_vehicle_day = {}
    per_day = {}
    for (vehicle, code, day), d in days.items():
        sev = 'Medium' if d['group']['severity'] == 'Med' else d['group']['severity']
        for bucket, key in ((per_vehicle, vehicle), (per_vehicle_day, (vehicle, day)), (per_day, day)):
            b = bucket.setdefault(key, {'count': 0, 'codes': set(), 'vehicles': set(), 'days': set(),
                                        'sev': defaultdict(int), 'first': None, 'last': None})
            b['count'] += d['count']
            b['codes'].add(code)
            b['vehicles'].add(vehicle)
            if day:
                b['days'].add(day)
            b['sev'][sev] += d['count']
            for edge, pick in (('first', min), ('last', max)):
                if d[edge]:
                    b[edge] = d[edge] if b[edge] is None else pick(b[edge], d[edge])

    def fmt_day(day):
        return day.strftime('%d %b %Y') if day else 'No time'

    far = datetime.max.date()
    sev_headers = [f'{s} Occurrences' for s in SEVERITIES]

    vehicle_rows = [
        [v, b['count'], len(b['days']), len(b['codes']), *_severity_counts(b['sev']),
         _fmt_dt(b['first']), _fmt_dt(b['last'])]
        for v, b in sorted(per_vehicle.items(), key=lambda kv: (-kv[1]['count'], kv[0]))
    ]
    _write_sheet(wb, 'Vehicle Summary',
                 ['Vehicle', 'Total Occurrences', 'Days With Occurrences', 'Distinct DTC Codes', *sev_headers,
                  'First Occurrence', 'Last Occurrence'], vehicle_rows)

    day_rows = [
        [v, fmt_day(day), b['count'], len(b['codes']), *_severity_counts(b['sev']),
         _fmt_time(b['first']), _fmt_time(b['last'])]
        for (v, day), b in sorted(per_vehicle_day.items(), key=lambda kv: (kv[0][0], kv[0][1] or far))
    ]
    _write_sheet(wb, 'Vehicle Day-wise',
                 ['Vehicle', 'Date', 'Total Occurrences', 'Distinct DTC Codes', *sev_headers,
                  'First Time (IST)', 'Last Time (IST)'], day_rows)

    total_rows = [
        [fmt_day(day), b['count'], len(b['vehicles']), len(b['codes']), *_severity_counts(b['sev'])]
        for day, b in sorted(per_day.items(), key=lambda kv: kv[0] or far)
    ]
    _write_sheet(wb, 'Daily Totals',
                 ['Date', 'Total Occurrences', 'Vehicles Affected', 'Distinct DTC Codes', *sev_headers], total_rows)


def build_workbook(events, vendor, filters, mode=DETAILED):
    """-> (xlsx bytes, number of events in the file)."""
    spv = (filters.get('spv') or '').upper()
    groups, days, total = aggregate(events, vendor, filters)

    is_nagpur = spv == 'NAGPUR'
    code_header = 'Subsystem' if is_nagpur else 'DTC Code'
    hide_code = spv in HIDE_DTC_COL_PROJECTS

    def code_cell(g):
        if is_nagpur:   # a Subsystem that only repeats the System is noise, as on the page
            same = (g['subsystem'] or '').strip().lower() == (g['system'] or '').strip().lower()
            return '' if same else g['subsystem']
        return g['dtc_code']

    def order(g):
        return (SEVERITY_ORDER.get(g['severity'], 4), -g['count'], g['vehicle'], g['dtc_code'])

    ordered = sorted(groups.values(), key=order)

    summary_rows = [
        [g['vehicle'], g['description'], g['severity'], (g['system'] or '').replace('_', ' '),
         *([] if hide_code else [code_cell(g)]),
         _fmt_dt(g['first']), _fmt_dt(g['last']), g['count'], len(g['days']),
         '; '.join(g['symptoms']), '; '.join(g['causes'])]
        for g in ordered
    ]
    summary_headers = ['Vehicle', 'Description', 'Severity', 'System', *([] if hide_code else [code_header]),
                       'First Occurrence', 'Last Occurrence', 'Total Occurrences', 'Days With Occurrences',
                       'Symptoms', 'Causes']

    day_rows = []
    for key in sorted(days, key=lambda k: (order(days[k]['group']), k[2] or datetime.min.date())):
        d = days[key]
        g = d['group']
        day_rows.append([
            g['vehicle'], g['description'], g['severity'], (g['system'] or '').replace('_', ' '),
            *([] if hide_code else [code_cell(g)]),
            d['day'].strftime('%d %b %Y') if d['day'] else 'No time',
            d['count'], _fmt_time(d['first']), _fmt_time(d['last']),
        ])
    day_headers = ['Vehicle', 'Description', 'Severity', 'System', *([] if hide_code else [code_header]),
                   'Date', 'Occurrences', 'First Time (IST)', 'Last Time (IST)']

    per_day = defaultdict(lambda: {'count': 0, 'vehicles': set(), 'codes': set()})
    for (vehicle, code, day), d in days.items():
        t = per_day[day]
        t['count'] += d['count']
        t['vehicles'].add(vehicle)
        t['codes'].add(code)
    total_rows = [
        [day.strftime('%d %b %Y') if day else 'No time', t['count'], len(t['vehicles']), len(t['codes'])]
        for day, t in sorted(per_day.items(), key=lambda kv: kv[0] or datetime.min.date())
    ]

    wb = Workbook()
    wb.remove(wb.active)
    if mode == SUMMARISED:
        _write_summarised_sheets(wb, groups, days)
    else:
        _write_sheet(wb, 'Summary', summary_headers, summary_rows)
        _write_sheet(wb, 'Day-wise', day_headers, day_rows)
        _write_sheet(wb, 'Daily Totals', ['Date', 'Total Occurrences', 'Vehicles Affected', 'Distinct DTC Codes'], total_rows)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), total


def _build_job(job, mode):
    events, vendor = fetch_events(job.filters)
    return build_workbook(events, vendor, job.filters, mode)


def build_dtc_daywise(job):
    """Detailed job entry point: -> (xlsx bytes, event count)."""
    return _build_job(job, DETAILED)


def build_dtc_summarised(job):
    """Summarised job entry point: -> (xlsx bytes, event count)."""
    return _build_job(job, SUMMARISED)


def _safe(text):
    return ''.join(c if c.isalnum() or c in '-_' else '_' for c in str(text)).strip('_')


def file_name(job, mode):
    """e.g. ULTRATECH_DTC_Alerts_Detailed_DayWise_2026-10-01_to_2026-10-15[_MH12AB1234][_P0A1F].xlsx"""
    f = job.filters
    start, end = f.get('start_date', ''), f.get('end_date', '')
    period = start if start == end else f'{start}_to_{end}'
    kind = 'Detailed_DayWise' if mode == DETAILED else 'Summary_DayWise'
    parts = [_safe(f.get('spv', 'ALL')), 'DTC_Alerts', kind, period]
    for key in ('vehicle_number', 'dtc_code'):
        if f.get(key):
            parts.append(_safe(f[key]))
    return '_'.join(p for p in parts if p) + '.xlsx'
