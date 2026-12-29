"""
Battery Intervention "Summary report" workbook.

Sheets: an Overall Summary (by project, then by project and depot), a Summary
per project with its depots side by side, and one Interventions sheet listing
every log in the period. Project is the log's ``depot`` field and depot is
``project_depot`` (falling back to the project), the same grouping the
Incidence Resolution Tracker uses.
"""
import io
from collections import Counter, defaultdict

from django.core.exceptions import ObjectDoesNotExist
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

# The reverse relations used below (risk_assessment, lessons_learned, capa_actions) only exist
# once these models are loaded, so import them explicitly rather than rely on import order.
from vehicle.models.capa_action import CAPAAction  # noqa: F401
from vehicle.models.lesson_learned import LessonsLearned  # noqa: F401
from vehicle.models.risk_assesment import RiskAssessment  # noqa: F401
from vehicle.service import intervention_export

from reports.xlsx_safe import append_row
from reports.incidence_tracker import (
    CATEGORY_ROWS,
    _BODY_FONT,
    _BORDER,
    _BAND_FILL,
    _DARK,
    _SECTION_FONT,
    _TOTAL_FILL,
    _header_row,
    _sheet_name,
    _style_rows,
    _title_block,
    _widths,
    categorize,
)

STATUS_ORDER = [
    ('open', 'Open'), ('acknowledged', 'Acknowledged'), ('in_progress', 'In Progress'),
    ('under_review', 'Under Review'), ('resolved', 'Resolved'), ('closed', 'Closed'),
]
SEVERITY_ORDER = [('critical', 'Critical'), ('high', 'High'), ('medium', 'Medium'), ('low', 'Low')]
CLOSED_STATUSES = ('resolved', 'closed')

INTERVENTION_HEADERS = [
    '#', 'Issue ID', 'Reported Date', 'Resolved Date',
    'Vehicle No.', 'Vehicle Model', 'Project', 'Depot',
    'Alarm Type', 'Category', 'Severity', 'Status',
    'Battery Pack / Serial', 'Asset Tag', 'Affected Qty', 'Fault Code',
    'RCA Category', 'RCA Methodology',
    'Issue Description', 'Cause', 'Solution', 'Preventive Measures',
    'Downtime (hrs)', 'Effectiveness',
    'Target Closure Date', 'Owner', 'Re-inspection Date',
    'Reported By', 'Resolved By', 'Last Updated By',
    *intervention_export.HEADERS,
    'CAPA Count', 'CAPA Open', 'CAPA Overdue',
    'RPN Score', 'Regulatory Notification',
    'Avg Detect (hrs)', 'Avg Resolve (hrs)', 'Recurrence',
    'Remarks',
]
_DATE_COLUMNS = {'Reported Date', 'Resolved Date', 'Target Closure Date', 'Re-inspection Date'}
_TEXT_COLUMNS = {'Issue Description': 50, 'Cause': 40, 'Solution': 40, 'Preventive Measures': 36, 'Remarks': 36, 'Acknowledgement Note': 30}


class _Bucket:
    """Counts for one project or one depot."""

    def __init__(self):
        self.total = 0
        self.status = Counter()
        self.severity = Counter()
        self.category = Counter()
        self.downtime = 0.0

    def add(self, log):
        self.total += 1
        self.status[log.status] += 1
        self.severity[log.severity] += 1
        self.category[categorize(log.alarm_type)] += 1
        self.downtime += log.downtime_hours or 0

    @property
    def closed(self):
        return sum(self.status[s] for s in CLOSED_STATUSES)


def _project_of(log):
    return (log.depot or '').strip() or 'Unassigned'


def _depot_of(log):
    return (log.project_depot or log.depot or '').strip() or 'Unassigned'


def _collect(logs):
    """-> (projects: {project: _Bucket}, depots: {project: {depot: _Bucket}}) """
    projects = defaultdict(_Bucket)
    depots = defaultdict(lambda: defaultdict(_Bucket))
    for log in logs:
        projects[_project_of(log)].add(log)
        depots[_project_of(log)][_depot_of(log)].add(log)
    return projects, depots


def _put(ws, row, values):
    for col, value in enumerate(values, 1):
        ws.cell(row=row, column=col, value=value)


# --- Overall Summary ---------------------------------------------------------

_PROJECT_HEADERS = ['Project', 'Total', 'Open', 'Acknowledged', 'In Progress', 'Under Review', 'Resolved', 'Closed',
                    'Critical', 'High', 'Closure Rate', 'Total Downtime (hrs)']
# Column letters / numbers below follow the order above.
_RESOLVED_COL, _CLOSED_COL, _RATE_COL, _DOWNTIME_COL = 'G', 'H', 11, 12


def _project_table(ws, start_row, projects):
    _header_row(ws, start_row, _PROJECT_HEADERS)
    r = start_row
    for name in sorted(projects, key=str.lower):
        b = projects[name]
        r += 1
        _put(ws, r, [name, b.total] + [b.status[k] for k, _ in STATUS_ORDER]
             + [b.severity['critical'], b.severity['high'], None, round(b.downtime, 1)])
        ws.cell(row=r, column=_RATE_COL, value=f'=IF(B{r}=0,0,({_RESOLVED_COL}{r}+{_CLOSED_COL}{r})/B{r})')
    first, last = start_row + 1, r
    r += 1
    total_row = r
    _put(ws, r, ['Grand Total'] + [f'=SUM({get_column_letter(c)}{first}:{get_column_letter(c)}{last})'
                                    for c in range(2, _RATE_COL)] + [None, f'=SUM(L{first}:L{last})'])
    ws.cell(row=r, column=_RATE_COL, value=f'=IF(B{r}=0,0,({_RESOLVED_COL}{r}+{_CLOSED_COL}{r})/B{r})')
    _style_rows(ws, first, r, len(_PROJECT_HEADERS), bold_rows={total_row}, pct_col=_RATE_COL)
    for rr in range(first, r + 1):
        ws.cell(row=rr, column=_DOWNTIME_COL).number_format = '0.0'
    return r


def _breakdown_table(ws, start_row, projects, depots):
    ncats = len(CATEGORY_ROWS)
    headings = ['Project / Depot'] + CATEGORY_ROWS + ['Total', 'Closed', 'Open', 'Closure Rate']
    _header_row(ws, start_row, headings)
    tot, clo = get_column_letter(ncats + 2), get_column_letter(ncats + 3)

    def derived(r):
        ws.cell(row=r, column=ncats + 2, value=f'=SUM(B{r}:{get_column_letter(ncats + 1)}{r})')
        ws.cell(row=r, column=ncats + 4, value=f'={tot}{r}-{clo}{r}')
        ws.cell(row=r, column=ncats + 5, value=f'=IF({tot}{r}=0,0,{clo}{r}/{tot}{r})')

    r = start_row
    project_rows = []
    for name in sorted(projects, key=str.lower):
        r += 1
        pr = r
        project_rows.append(pr)
        ws.cell(row=pr, column=1, value=name)
        for depot in sorted(depots[name], key=str.lower):
            r += 1
            b = depots[name][depot]
            ws.cell(row=r, column=1, value=f'      {depot}')
            for i, cat in enumerate(CATEGORY_ROWS, 2):
                ws.cell(row=r, column=i, value=b.category[cat])
            ws.cell(row=r, column=ncats + 3, value=b.closed)
            derived(r)
        first_depot, last_depot = pr + 1, r
        for i in list(range(2, ncats + 2)) + [ncats + 3]:
            col = get_column_letter(i)
            ws.cell(row=pr, column=i, value=f'=SUM({col}{first_depot}:{col}{last_depot})')
        derived(pr)

    r += 1
    grand = r
    ws.cell(row=r, column=1, value='Grand Total')
    for i in list(range(2, ncats + 2)) + [ncats + 3]:
        col = get_column_letter(i)
        ws.cell(row=r, column=i, value='=' + '+'.join(f'{col}{p}' for p in project_rows) if project_rows else 0)
    derived(r)
    ncols = len(headings)
    _style_rows(ws, start_row + 1, r, ncols, bold_rows=set(project_rows) | {grand}, pct_col=ncols)
    return r


def _build_overall(wb, projects, depots, period_label):
    from datetime import date

    ws = wb.create_sheet(title='Overall Summary', index=0)
    ws.sheet_properties.tabColor = _DARK
    ncols = max(len(_PROJECT_HEADERS), len(CATEGORY_ROWS) + 5)
    _title_block(ws, 'Battery Intervention Summary - Overall',
                 f'Period: {period_label}   |   Generated {date.today():%d %b %Y}', ncols)
    ws.cell(row=4, column=1, value='Interventions by project').font = _SECTION_FONT
    last = _project_table(ws, 5, projects)
    ws.cell(row=last + 3, column=1, value='Interventions by project and depot').font = _SECTION_FONT
    _breakdown_table(ws, last + 4, projects, depots)
    _widths(ws, ncols, first=36, other=16)
    ws.freeze_panes = 'B4'


# --- Per-project summary (depots side by side) --------------------------------

def _build_project_sheet(wb, name, project, depot_buckets, period_label):
    from datetime import date

    ws = wb.create_sheet(title=name)
    ws.sheet_properties.tabColor = '475569'
    depot_names = sorted(depot_buckets, key=str.lower)
    ncols = len(depot_names) + 2
    _title_block(ws, f'{project} - Summary by Depot',
                 f'Period: {period_label}   |   Generated {date.today():%d %b %Y}   |   {len(depot_names)} depot(s)',
                 max(ncols, 4))
    _header_row(ws, 4, ['Metric'] + depot_names + ['Total'])

    r = 4
    group_rows, total_rows, pct_rows = set(), set(), set()
    pos = {}

    def group(title):
        nonlocal r
        r += 1
        ws.cell(row=r, column=1, value=title)
        group_rows.add(r)

    def line(label, getter, key=None, fmt=None):
        nonlocal r
        r += 1
        ws.cell(row=r, column=1, value=label)
        for i, d in enumerate(depot_names, 2):
            ws.cell(row=r, column=i, value=getter(depot_buckets[d]))
            if fmt:
                ws.cell(row=r, column=i).number_format = fmt
        ws.cell(row=r, column=ncols, value=f'=SUM(B{r}:{get_column_letter(ncols - 1)}{r})')
        if fmt:
            ws.cell(row=r, column=ncols).number_format = fmt
        if key:
            pos[key] = r
        return r

    group('By category')
    for cat in CATEGORY_ROWS:
        line(cat, lambda b, c=cat: b.category[c])
    r += 1
    pos['total'] = r
    total_rows.add(r)
    ws.cell(row=r, column=1, value='Total Interventions')
    first_cat = pos['total'] - len(CATEGORY_ROWS)
    for c in range(2, ncols + 1):
        col = get_column_letter(c)
        ws.cell(row=r, column=c, value=f'=SUM({col}{first_cat}:{col}{r - 1})')

    group('By status')
    for key, label in STATUS_ORDER:
        line(label, lambda b, k=key: b.status[k], key=key)
    r += 1
    pos['rate'] = r
    pct_rows.add(r)
    ws.cell(row=r, column=1, value='Closure Rate (Resolved + Closed)')
    for c in range(2, ncols + 1):
        col = get_column_letter(c)
        ws.cell(row=r, column=c,
                value=f'=IF({col}{pos["total"]}=0,0,({col}{pos["resolved"]}+{col}{pos["closed"]})/{col}{pos["total"]})')

    group('By severity')
    for key, label in SEVERITY_ORDER:
        line(label, lambda b, k=key: b.severity[k])

    group('Downtime')
    line('Total Downtime (hrs)', lambda b: round(b.downtime, 1), fmt='0.0')

    _style_rows(ws, 5, r, ncols, bold_rows=group_rows | total_rows, pct_rows=pct_rows)
    for gr in group_rows:  # group label rows read as section dividers
        for c in range(1, ncols + 1):
            ws.cell(row=gr, column=c).fill = _TOTAL_FILL
    _widths(ws, max(ncols, 4), first=36, other=20)
    ws.freeze_panes = 'B5'


# --- Interventions sheet ------------------------------------------------------

def _intervention_row(idx, log):
    capas = list(log.capa_actions.all())
    try:
        risk = log.risk_assessment
        rpn, reg = risk.rpn_score, ('Yes' if risk.regulatory_notification_required else 'No')
    except ObjectDoesNotExist:
        rpn, reg = None, None
    try:
        ll = log.lessons_learned
        detect, resolve, recur = ll.time_to_detect_hours, ll.time_to_resolve_hours, ll.recurrence_count
    except ObjectDoesNotExist:
        detect = resolve = recur = None

    return [
        idx, log.issue_id, log.issue_reported_date, log.issue_resolved_date,
        log.vehicle_number, log.vehicle_model or '', _project_of(log), _depot_of(log),
        log.alarm_display or log.alarm_type or '', categorize(log.alarm_type), log.get_severity_display(), log.get_status_display(),
        log.battery_pack_id_serial_number or '', log.asset_tag or '', log.affected_quantity,
        log.fault_code or '',
        log.get_rca_category_display() if log.rca_category else '', log.rca_methodology or '',
        log.issue or '', log.cause or '', log.solution or '', log.preventive_measures or '',
        log.downtime_hours, log.get_effectiveness_check_display(),
        log.target_closure_date, log.owner or '', log.reinspection_date,
        log.reported_by.get_full_name() if log.reported_by else '', log.resolved_by or '',
        log.last_updated_by.get_full_name() if log.last_updated_by else '',
        *intervention_export.columns(log),
        len(capas), sum(1 for c in capas if c.status == 'open'), sum(1 for c in capas if c.status == 'overdue'),
        rpn, reg, detect, resolve, recur, log.remarks or '',
    ]


def _build_interventions(wb, name, logs):
    from openpyxl.styles import Alignment

    ws = wb.create_sheet(title=name)
    ws.sheet_properties.tabColor = '2563EB'
    _header_row(ws, 1, INTERVENTION_HEADERS, height=36)
    for idx, log in enumerate(logs, 1):
        append_row(ws, _intervention_row(idx, log))
    for r in range(2, ws.max_row + 1):
        for c, heading in enumerate(INTERVENTION_HEADERS, 1):
            cell = ws.cell(row=r, column=c)
            cell.font = _BODY_FONT
            cell.border = _BORDER
            wrap = heading in _TEXT_COLUMNS
            cell.alignment = Alignment(vertical='top', wrap_text=wrap)
            if heading in _DATE_COLUMNS:
                cell.number_format = 'DD-MMM-YYYY'
                cell.alignment = Alignment(vertical='top', horizontal='center')
            if r % 2 == 1:
                cell.fill = _BAND_FILL
    for c, heading in enumerate(INTERVENTION_HEADERS, 1):
        ws.column_dimensions[get_column_letter(c)].width = _TEXT_COLUMNS.get(
            heading, 6 if heading == '#' else 20 if heading in _DATE_COLUMNS | {'Alarm Type', 'Category'} else 15)
    ws.freeze_panes = 'C2'
    ws.auto_filter.ref = f"A1:{get_column_letter(len(INTERVENTION_HEADERS))}{max(ws.max_row, 2)}"


def build_summary_xlsx(queryset, period_label=''):
    """Return the Summary report workbook for ``queryset`` as .xlsx bytes."""
    logs = list(
        queryset.select_related('reported_by', 'last_updated_by', 'acknowledged_by', 'risk_assessment', 'lessons_learned')
        .prefetch_related('capa_actions', 'work_logs')
        .order_by('-issue_reported_date', '-id')
    )
    projects, depots = _collect(logs)
    period_label = period_label or 'All dates'

    wb = Workbook()
    wb.remove(wb.active)
    used = {'overall summary', 'interventions'}
    plan = [(p, _sheet_name(f'Summary - {p}', used)) for p in sorted(projects, key=str.lower)]

    _build_overall(wb, projects, depots, period_label)
    for project, sheet in plan:
        _build_project_sheet(wb, sheet, project, depots[project], period_label)
    _build_interventions(wb, 'Interventions', logs)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
