"""
DTC Alerts day-wise downloads.

Built by a background job (see ``reports.tasks``): every DTC event in the chosen period is
fetched from the events API and written to one workbook. The events API returns *sessions* (one
row per run of the same alarm, with a first and a last occurrence), so every count in the file is a
number of sessions, a session is counted on the day it started, and First/Last Occurrence are the
earliest start and the latest end. Two flavours:

**Detailed** (per alarm; the unified DTC code is shown, the vendor's own code never is)
* Summary        one row per vehicle x alarm x severity (the page's table, plus the total sessions and
                 the time they added up to; an alarm only gets two rows if its events carry two
                 different severities)
* Day-wise       one row per vehicle x alarm x severity x day, with that day's session count and time
* Daily Totals   one row per day across everything in the file
* Events         every session on its own row: vehicle, spv, depot, alarm, unified DTC code, severity,
                 system, first and last occurrence and how long it lasted (streamed from disk, so a
                 big period does not have to fit in memory; capped at Excel's row limit)

**Summarised** (no alarm level)
* Vehicle Summary   one row per vehicle: totals, days active, severity split
* Vehicle Day-wise  one row per vehicle x day: total sessions, distinct alarms, severity split
* Daily Totals      one row per day across everything in the file

The job's ``filters`` carry what the page had selected: ``spv``, ``start_date``, ``end_date`` and
optionally ``vehicle_number``, ``dtc_code`` (the unified code; a filter only, never printed), ``severities`` (list) and ``system``.
"""
import io
import logging
import pickle
import tempfile
import time
from collections import OrderedDict, defaultdict
from datetime import datetime

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

from dashboard.export_safety import FORMULA_STARTS
from reports.incidence_tracker import _BORDER, _CENTER, _HEADER_FILL, _HEADER_FONT, _LEFT_CENTER
from reports.models.report_export_job import ReportExportJob
from reports.report_exports import _write_xlsx_sheet
from vehicle.service.webhook_Service import EVENTS_MAX_PAGE_SIZE, fetch_alerts_page, fetch_dtc_symptoms
from vehicle.service.dtc_codes import public_code
from vehicle.views.vehicle_alerts import IST, _norm_severity, _vendor_for
from dashboard.spv_registry import projects_where

logger = logging.getLogger(__name__)

PAGE_SIZE = EVENTS_MAX_PAGE_SIZE      # the events API never returns more than this per page
MAX_PAGES = 2000         # 2 million sessions -- a guard against a runaway cursor, far above real use
DEDUPE_WINDOW = 20000    # how many recent event ids are remembered to catch a repeat across page borders
PAGE_ATTEMPTS = 3        # tries per page of the events API before the report fails
PAGE_RETRY_SECONDS = 2
EVENTS_SHEET_MAX_ROWS = 250_000     # the workbook is saved in memory, so keep it to a size a worker can hold
                                    # (Excel itself allows 1,048,576 rows a sheet)
DATETIME_FORMAT = 'dd mmm yyyy hh:mm:ss'
SEVERITY_ORDER = {'Critical': 0, 'High': 1, 'Medium': 2, 'Low': 3, 'Unknown': 4}
DETAILED, SUMMARISED = 'detailed', 'summarised'


def _event_time(raw):
    """Event timestamp as an aware IST datetime, or None."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).astimezone(IST)
    except (ValueError, TypeError):
        return None


def _fetch_page(filters, vendor, cursor):
    """One page of events, retried a couple of times so a single hiccup does not lose a long pull."""
    spv = filters.get('spv')
    for attempt in range(1, PAGE_ATTEMPTS + 1):
        page = fetch_alerts_page(
            vendor=vendor, spv=spv,
            vehicle_number=filters.get('vehicle_number') or None,
            start_date=filters.get('start_date') or None, end_date=filters.get('end_date') or None,
            page_size=PAGE_SIZE, cursor=cursor,
        )
        if page.get('success'):
            return page
        if attempt == PAGE_ATTEMPTS:
            raise RuntimeError(f"events API failed: {page.get('error')}")
        logger.warning("DTC events API page failed (attempt %d/%d): %s", attempt, PAGE_ATTEMPTS, page.get('error'))
        time.sleep(PAGE_RETRY_SECONDS * attempt)


def iter_events(filters, on_page=None):
    """Yield every event for the filters, one page at a time (so callers never hold them all).
    ``on_page`` is called after each page is fetched. Raises RuntimeError if the events API keeps
    failing, or if there are more than ``MAX_PAGES`` pages (a partial file must not look complete)."""
    vendor = _vendor_for(filters.get('spv'))
    # The page filters by the unified code. The events API's own ``dtc_code`` filter takes the vendor's
    # code, which the page does not have, so the filter is applied here instead.
    wanted_code = str(filters.get('dtc_code') or '').strip().upper()
    cursor = None
    for _ in range(MAX_PAGES):
        page = _fetch_page(filters, vendor, cursor)
        if on_page:
            on_page()
        results = page.get('results', [])
        if wanted_code:
            results = [r for r in results if public_code(r) == wanted_code]
        yield from results
        if not page.get('has_next') or not page.get('next_cursor'):
            return
        cursor = page['next_cursor']
    raise RuntimeError(
        f"more than {MAX_PAGES * PAGE_SIZE} events in this period; choose a shorter period or add a filter")


def fetch_events(filters):
    """Every event for the filters as a list, plus the vendor. Prefer ``iter_events`` for big pulls."""
    return list(iter_events(filters)), _vendor_for(filters.get('spv'))


def _wanted(severity, system, filters):
    severities = {'Medium' if s == 'Med' else s for s in (filters.get('severities') or [])}
    if severities and ('Medium' if severity == 'Med' else severity) not in severities:
        return False
    wanted_system = filters.get('system')
    return not wanted_system or wanted_system == 'all' or system == wanted_system


def _fmt_duration(seconds):
    """Seconds as HH:MM:SS (hours keep counting past 24), or '' when it is not known."""
    if seconds is None:
        return ''
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}'


def _naive(when):
    """An IST datetime as plain wall-clock time: Excel has no time zones, the headers say IST."""
    return when.replace(tzinfo=None) if when else None


SESSION_HEADERS = ['Vehicle', 'SPV', 'Depot', 'Vendor', 'Description', 'Unified DTC Code', 'Severity', 'System',
                   'Subsystem', 'Pack', 'First Occurrence (IST)', 'Last Occurrence (IST)', 'Duration (hh:mm:ss)',
                   'Duration (min)', 'Received (IST)']
SESSION_WIDTHS = [14, 12, 14, 12, 40, 26, 10, 14, 16, 8, 22, 22, 18, 14, 22]


def _widen(entry, started, ended):
    """Stretch the entry's first/last occurrence to cover a session that ran from ``started`` to ``ended``."""
    if started:
        entry['first'] = started if entry['first'] is None or started < entry['first'] else entry['first']
    if ended:
        entry['last'] = ended if entry['last'] is None or ended > entry['last'] else entry['last']


class Aggregator:
    """Counts sessions as they stream past: per vehicle x DTC x severity (``groups``) and per day
    within that (``days``). Only the counts are kept, never the events, so memory follows the
    number of distinct vehicle/code/day combinations rather than the number of events.

    ``symptoms`` is the DTC catalogue lookup (``fetch_dtc_symptoms``): events no longer carry
    symptoms/causes, so they are added by unified code. Leave it out to skip that.

    Severity is part of the key, so a code whose severity differs between events is counted under
    each severity instead of all under the first one seen. An event that carries an id is counted
    once even if the API repeats it across pages.

    ``keep_sessions`` also writes every session to a temporary file (not to memory) for the Events
    sheet; ``iter_sessions`` reads them back and ``close`` removes the file.
    """

    def __init__(self, vendor, filters, symptoms=None, keep_sessions=False):
        self.vendor, self.filters, self.symptoms = vendor, filters, symptoms or {}
        self.groups, self.days = {}, {}
        self.total = 0
        self.keep_sessions = keep_sessions
        self._sessions = tempfile.TemporaryFile() if keep_sessions else None
        self.sessions_listed = 0   # sessions written for the Events sheet
        self.sessions_skipped = 0  # sessions over the sheet's row limit
        self.untimed = 0           # events whose timestamp could not be read
        self._seen = OrderedDict()     # recent event ids only, so memory does not grow with the event count

    def add(self, ev):
        severity = _norm_severity(ev.get('severity'), self.vendor)
        severity = 'Medium' if severity == 'Med' else severity
        severity = severity or 'Unknown'
        system = ev.get('system') or ''
        if not _wanted(severity, system, self.filters):
            return
        event_id = ev.get('id') or ev.get('event_id')
        if event_id is not None:
            if event_id in self._seen:
                return
            self._seen[event_id] = None
            if len(self._seen) > DEDUPE_WINDOW:
                self._seen.popitem(last=False)

        # One event = one session: it ran from first_occurrence to last_occurrence (= event_timestamp).
        # Vendors that do not track sessions leave first/last out; those are zero-length sessions.
        ended = _event_time(ev.get('last_occurrence') or ev.get('event_timestamp'))
        started = _event_time(ev.get('first_occurrence')) or ended
        if started and ended and started > ended:
            started = ended
        if ended is None:
            self.untimed += 1
        vehicle, code = ev.get('vehicle_number') or '?', public_code(ev)
        self.total += 1

        unified = (ev.get('unified_dtc_code') or '').strip()
        spv = ev.get('spv') or self.filters.get('spv') or ''
        seconds = max(0, int((ended - started).total_seconds())) if started and ended else None
        catalogue = self.symptoms.get(unified.upper()) or {}
        own_symptoms, own_causes = ev.get('symptoms'), ev.get('causes')
        g = self.groups.setdefault((vehicle, code, severity), {
            'vehicle': vehicle, 'dtc_code': code, 'description': ev.get('description') or '',
            'unified': unified, 'spv': spv, 'depot': ev.get('depot') or '',
            'severity': severity, 'system': system, 'subsystem': ev.get('subsystem') or '',
            'symptoms': own_symptoms if isinstance(own_symptoms, list) and own_symptoms else catalogue.get('symptoms', []),
            'causes': own_causes if isinstance(own_causes, list) and own_causes else catalogue.get('causes', []),
            'count': 0, 'first': None, 'last': None, 'days': set(), 'seconds': 0, 'longest': 0,
        })
        g['count'] += 1
        g['seconds'] += seconds or 0
        g['longest'] = max(g['longest'], seconds or 0)
        if not g['unified'] and unified:
            g['unified'] = unified
        _widen(g, started, ended)
        # A session is counted on the day it started.
        day = started.date() if started else None
        if day:
            g['days'].add(day)

        d = self.days.setdefault((vehicle, code, severity, day),
                                 {'group': g, 'day': day, 'count': 0, 'first': None, 'last': None, 'seconds': 0})
        d['count'] += 1
        d['seconds'] += seconds or 0
        _widen(d, started, ended)

        if self._sessions is not None:
            if self.sessions_listed >= EVENTS_SHEET_MAX_ROWS:
                self.sessions_skipped += 1
                return
            pack = (ev.get('pack') or '').strip()
            pickle.dump((
                vehicle, spv, ev.get('depot') or '', ev.get('vendor') or '', ev.get('description') or '',
                unified, severity, (system or '').replace('_', ' '), ev.get('subsystem') or '',
                '' if pack in ('—', '-') else pack,
                _naive(started), _naive(ended), seconds, _naive(_event_time(ev.get('received_at'))),
            ), self._sessions, protocol=pickle.HIGHEST_PROTOCOL)
            self.sessions_listed += 1

    def iter_sessions(self):
        """Every session written so far, in the order the API sent them (newest first)."""
        if self._sessions is None:
            return
        self._sessions.flush()
        self._sessions.seek(0)
        while True:
            try:
                yield pickle.load(self._sessions)
            except EOFError:
                return

    def close(self):
        if self._sessions is not None:
            self._sessions.close()
            self._sessions = None

    def result(self):
        if self.untimed:
            logger.warning("DTC export: %d event(s) had no readable timestamp and are listed under 'No time'",
                           self.untimed)
        return self.groups, self.days, self.total


def aggregate(events, vendor, filters, symptoms=None):
    """-> (groups, days, total) for a list of events (see ``Aggregator``)."""
    agg = Aggregator(vendor, filters, symptoms)
    for ev in events:
        agg.add(ev)
    return agg.result()


def _plain(ws, value):
    """A data cell for a write-only sheet. Text from the events API that starts with = + - @ tab or CR
    is stored as a text cell (never a formula, and no stray quote shows); datetimes get a readable format."""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        cell = WriteOnlyCell(ws, value=value)
        cell.data_type = 's'
        return cell
    if isinstance(value, datetime):
        cell = WriteOnlyCell(ws, value=value)
        cell.number_format = DATETIME_FORMAT
        return cell
    return value


def _stream_sheet(wb, title, headers, rows, widths=None, note=None):
    """Add a sheet to a write-only workbook: styled header, frozen header row, filter, column widths.
    ``rows`` may be a generator -- rows are written as they come, so nothing is held in memory.
    Without ``widths`` the rows are read once up front to size the columns."""
    ws = wb.create_sheet(title=title[:31])
    if widths is None:
        rows = list(rows)
        widths = [len(str(h)) for h in headers]
        for row in rows:
            for i, val in enumerate(row):
                widths[i] = max(widths[i], len(str(val)) if val is not None else 0)
        widths = [min(max(w + 2, 10), 60) for w in widths]
    for i, width in enumerate(widths, 1):          # sheet settings have to come before the first row
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = 'A2'

    head = []
    for i, text in enumerate(headers, 1):
        cell = WriteOnlyCell(ws, value=text)
        cell.font, cell.fill, cell.border = _HEADER_FONT, _HEADER_FILL, _BORDER
        cell.alignment = _LEFT_CENTER if i == 1 else _CENTER
        head.append(cell)
    ws.append(head)

    count = 0
    for row in rows:
        ws.append([_plain(ws, v) for v in row])
        count += 1
    if note:
        ws.append([note])
    if count:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{count + 1}"
    return ws


def _fmt_dt(when):
    return when.strftime('%d %b %Y %H:%M:%S') if when else ''


def _fmt_time(when):
    return when.strftime('%H:%M:%S') if when else ''


def _write_sheet(wb, title, headers, rows):
    return _write_xlsx_sheet(wb, title, headers, rows, autofilter=True)


SEVERITIES = ('Critical', 'High', 'Medium', 'Low', 'Unknown')


def _severity_counts(counter):
    return [counter.get(s, 0) for s in SEVERITIES]


def _write_summarised_sheets(wb, groups, days):
    """Vehicle Summary, Vehicle Day-wise and Daily Totals -- totals only, no alarm-level rows."""
    per_vehicle = {}
    per_vehicle_day = {}
    per_day = {}
    for (vehicle, code, _severity, day), d in days.items():
        sev = d['group']['severity']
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
    sev_headers = [f'{s} Sessions' for s in SEVERITIES]

    vehicle_rows = [
        [v, b['count'], len(b['days']), len(b['codes']), *_severity_counts(b['sev']),
         _fmt_dt(b['first']), _fmt_dt(b['last'])]
        for v, b in sorted(per_vehicle.items(), key=lambda kv: (-kv[1]['count'], kv[0]))
    ]
    _write_sheet(wb, 'Vehicle Summary',
                 ['Vehicle', 'Total Sessions', 'Days With Occurrences', 'Distinct Alarms', *sev_headers,
                  'First Occurrence', 'Last Occurrence'], vehicle_rows)

    day_rows = [
        [v, fmt_day(day), b['count'], len(b['codes']), *_severity_counts(b['sev']),
         _fmt_time(b['first']), _fmt_time(b['last'])]
        for (v, day), b in sorted(per_vehicle_day.items(), key=lambda kv: (kv[0][0], kv[0][1] or far))
    ]
    _write_sheet(wb, 'Vehicle Day-wise',
                 ['Vehicle', 'Date', 'Total Sessions', 'Distinct Alarms', *sev_headers,
                  'First Time (IST)', 'Last Time (IST)'], day_rows)

    total_rows = [
        [fmt_day(day), b['count'], len(b['vehicles']), len(b['codes']), *_severity_counts(b['sev'])]
        for day, b in sorted(per_day.items(), key=lambda kv: kv[0] or far)
    ]
    _write_sheet(wb, 'Daily Totals',
                 ['Date', 'Total Sessions', 'Vehicles Affected', 'Distinct Alarms', *sev_headers], total_rows)


def build_workbook(events, vendor, filters, mode=DETAILED, symptoms=None):
    """-> (xlsx bytes, number of events in the file)."""
    agg = Aggregator(vendor, filters, symptoms, keep_sessions=(mode == DETAILED))
    try:
        for ev in events:
            agg.add(ev)
        return build_workbook_from_counts(*agg.result(), filters, mode, sessions=agg)
    finally:
        agg.close()


def build_workbook_from_counts(groups, days, total, filters, mode=DETAILED, sessions=None):
    """-> (xlsx bytes, number of events in the file), from the counts an ``Aggregator`` produced.

    ``sessions`` is that Aggregator (built with ``keep_sessions``); it adds the Events sheet to the
    detailed report."""
    spv = (filters.get('spv') or '').upper()

    is_nagpur = spv in projects_where('dtc_extra_column')
    # The vendor's own DTC code is never shown; the unified code is. NAGPUR also gets a Subsystem
    # column, as on the page.
    extra_headers = ['Subsystem'] if is_nagpur else []

    def extra_cells(g):
        if not is_nagpur:
            return []
        # a Subsystem that only repeats the System is noise, as on the page
        same = (g['subsystem'] or '').strip().lower() == (g['system'] or '').strip().lower()
        return ['' if same else g['subsystem']]

    def order(g):
        return (SEVERITY_ORDER.get(g['severity'], 4), -g['count'], g['vehicle'], g['dtc_code'])

    def who(g):
        return [g['vehicle'], g['spv'], g['depot'], g['description'], g['unified'], g['severity'],
                (g['system'] or '').replace('_', ' '), *extra_cells(g)]

    ordered = sorted(groups.values(), key=order)

    summary_rows = [
        [*who(g), _fmt_dt(g['first']), _fmt_dt(g['last']), g['count'], len(g['days']),
         _fmt_duration(g['seconds']), _fmt_duration(g['longest']),
         '; '.join(g['symptoms']), '; '.join(g['causes'])]
        for g in ordered
    ]
    who_headers = ['Vehicle', 'SPV', 'Depot', 'Description', 'Unified DTC Code', 'Severity', 'System', *extra_headers]
    summary_headers = [*who_headers, 'First Occurrence', 'Last Occurrence', 'Total Sessions', 'Days With Occurrences',
                       'Total Duration (hh:mm:ss)', 'Longest Session (hh:mm:ss)', 'Symptoms', 'Causes']

    day_rows = []
    for key in sorted(days, key=lambda k: (order(days[k]['group']), k[3] or datetime.min.date())):
        d = days[key]
        day_rows.append([
            *who(d['group']),
            d['day'].strftime('%d %b %Y') if d['day'] else 'No time',
            d['count'], _fmt_time(d['first']), _fmt_time(d['last']), _fmt_duration(d['seconds']),
        ])
    day_headers = [*who_headers, 'Date', 'Sessions', 'First Time (IST)', 'Last Time (IST)', 'Total Duration (hh:mm:ss)']

    per_day = defaultdict(lambda: {'count': 0, 'vehicles': set(), 'codes': set()})
    for (vehicle, code, _severity, day), d in days.items():
        t = per_day[day]
        t['count'] += d['count']
        t['vehicles'].add(vehicle)
        t['codes'].add(code)
    total_rows = [
        [day.strftime('%d %b %Y') if day else 'No time', t['count'], len(t['vehicles']), len(t['codes'])]
        for day, t in sorted(per_day.items(), key=lambda kv: kv[0] or datetime.min.date())
    ]

    if mode == SUMMARISED:
        wb = Workbook()
        wb.remove(wb.active)
        _write_summarised_sheets(wb, groups, days)
    else:
        # Write-only, so the Events sheet can be streamed from disk instead of held in memory.
        wb = Workbook(write_only=True)
        _stream_sheet(wb, 'Summary', summary_headers, summary_rows)
        _stream_sheet(wb, 'Day-wise', day_headers, day_rows)
        _stream_sheet(wb, 'Daily Totals', ['Date', 'Total Sessions', 'Vehicles Affected', 'Distinct Alarms'], total_rows)
        if sessions is not None and sessions.keep_sessions:
            skipped = sessions.sessions_skipped
            note = (f'{skipped:,} more session(s) are not listed (Excel holds at most about a million rows a sheet). '
                    'The other sheets include them; choose a shorter period or one vehicle to list them all.'
                    ) if skipped else None
            _stream_sheet(
                wb, 'Events', SESSION_HEADERS,
                ((*row[:12], _fmt_duration(row[12]),
                  round(row[12] / 60, 1) if row[12] is not None else None, row[13])
                 for row in sessions.iter_sessions()),
                widths=SESSION_WIDTHS, note=note)

    if filters.get('symptoms_unavailable'):
        if mode == SUMMARISED:
            _write_sheet(wb, 'Notes', ['Note'], [[SYMPTOMS_DOWN_NOTE]])
        else:
            _stream_sheet(wb, 'Notes', ['Note'], [[SYMPTOMS_DOWN_NOTE]])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), total


def _symptoms_for_export():
    """The symptoms lookup for a workbook. A catalogue outage would leave the Symptoms / Causes columns
    silently blank, so ask again a couple of times (bypassing the short "it just failed" memory)."""
    symptoms = fetch_dtc_symptoms()
    for attempt in range(2):
        if symptoms:
            break
        time.sleep(2 * (attempt + 1))
        symptoms = fetch_dtc_symptoms(force=True)
    if not symptoms:
        logger.warning('dtc export: the symptoms catalogue is unavailable; Symptoms/Causes will be blank')
    return symptoms


SYMPTOMS_DOWN_NOTE = ('The DTC symptoms catalogue could not be reached while this report was built, so the '
                      'Symptoms and Causes columns are empty. This is not a statement about the alarms. '
                      'Please generate the report again later.')


def _build_job(job, mode):
    symptoms = _symptoms_for_export()
    agg = Aggregator(_vendor_for(job.filters.get('spv')), job.filters, symptoms,
                     keep_sessions=(mode == DETAILED))
    try:
        # Touching the job after every page shows it is still alive, so a long pull is not mistaken for a dead one.
        heartbeat = lambda: ReportExportJob.objects.filter(pk=job.pk).update(updated_at=timezone.now())
        for ev in iter_events(job.filters, on_page=heartbeat):    # counted as they arrive; never all held
            agg.add(ev)
        filters = dict(job.filters, symptoms_unavailable=True) if not symptoms else job.filters
        return build_workbook_from_counts(*agg.result(), filters, mode, sessions=agg)
    finally:
        agg.close()


def build_dtc_daywise(job):
    """Detailed job entry point: -> (xlsx bytes, event count)."""
    return _build_job(job, DETAILED)


def build_dtc_summarised(job):
    """Summarised job entry point: -> (xlsx bytes, event count)."""
    return _build_job(job, SUMMARISED)


def _safe(text):
    return ''.join(c if c.isalnum() or c in '-_' else '_' for c in str(text)).strip('_')


def file_name(job, mode):
    """e.g. ULTRATECH_DTC_Alerts_Detailed_DayWise_2026-10-01_to_2026-10-15[_MH12AB1234].xlsx"""
    f = job.filters
    start, end = f.get('start_date', ''), f.get('end_date', '')
    period = start if start == end else f'{start}_to_{end}'
    kind = 'Detailed_DayWise' if mode == DETAILED else 'Summary_DayWise'
    parts = [_safe(f.get('spv', 'ALL')), 'DTC_Alerts', kind, period]
    if f.get('vehicle_number'):     # the code filter is deliberately not part of the name
        parts.append(_safe(f['vehicle_number']))
    return '_'.join(p for p in parts if p) + '.xlsx'
