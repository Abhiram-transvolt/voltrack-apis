"""
Incidence Resolution Tracker export for battery intervention logs.

Builds a workbook shaped like the ops team's "Incidence Resolution Tracker":
a Summary sheet, one Tracker sheet per project (the log's ``depot``) and a
Corrective Action Playbook. Category, next steps and timeline are not stored
on the log, so they are derived here from ``alarm_type`` and the log text.
"""
import io
import re
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from reports.xlsx_safe import append_row

CAT_HIGH_TEMP = 'High Temperature'
CAT_ALL_BATTERY = 'All Battery Faults'
CAT_HV = 'HV Faults'
CAT_BMS_COMM = 'BMS Communication Faults'
CAT_OTHER = 'Other / Unmapped'

TRACKER_CATEGORIES = [CAT_HIGH_TEMP, CAT_ALL_BATTERY, CAT_HV, CAT_BMS_COMM]

# (category, sub-category / trigger, next steps, timeline, responsible role, keywords)
# Keywords are matched (case-insensitive) against the log's cause/issue/solution/fault text.
PLAYBOOK = [
    (CAT_HIGH_TEMP, 'Low coolant level (<40 L) / coolant leakage / clamp loose',
     'Vacuum bleeding + coolant top-up; inspect and tighten or replace any loose hose clamp',
     'Same day (within shift)', 'Depot Maintenance Technician',
     ['coolant', 'air packet', 'leak', 'clamp']),
    (CAT_HIGH_TEMP, 'BCS gas level low', 'BCS gas levelling / recharge',
     'Same day (within shift)', 'Depot Maintenance Technician', ['gas level', 'gas leveling', 'gas levelling']),
    (CAT_HIGH_TEMP, 'BCS fuse burn',
     'Replace BCS fuse; check for repeat burns before returning to service',
     'Same day (within shift)', 'Depot Maintenance Technician', ['fuse']),
    (CAT_HIGH_TEMP, 'BCS / TCS cooling fan not working (dust-clogged or faulty)',
     "Dust removal / clean radiator and fan; replace fan if dust removal doesn't resolve it",
     'Same day (within shift)', 'Depot Maintenance Technician', ['fan', 'dust', 'radiator']),
    (CAT_HIGH_TEMP, 'BCS CAN wire / connector fault (BCS-VCU)', 'Refit or replace the CAN wire/connector',
     'Same day (within shift)', 'Depot Maintenance Technician', ['can wire', 'can connector']),
    (CAT_HIGH_TEMP, 'BCS LV wire/connector to ECU fault', 'Replace or reconnect the LV wire/connector to ECU',
     'Same day (within shift)', 'Depot Maintenance Technician', ['lv wire', 'lv connector']),
    (CAT_HIGH_TEMP, 'Low pickup / motor overheating (>85°C)',
     'Investigate for uneven cooling; perform BCS check and bleeding',
     'Same day (within shift)', 'Depot Maintenance Technician', ['pickup', 'motor overheat', 'motor temp']),
    (CAT_ALL_BATTERY, 'SOC imbalance (>10%) / Cell voltage imbalance (>200mV)',
     'Slow charge to 100% (0.12C-0.4C) or individual pack charge; if imbalance persists after 2 cycles, escalate to EKA',
     '24 hrs; escalate if unresolved after 2 charge cycles', 'Depot Maintenance Technician',
     ['imbalance', 'soc drop', 'soc jump', 'soc_jump']),
    (CAT_ALL_BATTERY, 'Contactor weld (>250A)',
     'Replace the welded contactor; if the same bus recurs, escalate to EKA for pre-charge circuit root-cause '
     'diagnosis (do not re-replace a 3rd time without EKA review)',
     'Same day; escalate on 2nd recurrence', 'Depot Technician + EKA Field Engineer',
     ['contactor', 'relay']),
    (CAT_ALL_BATTERY, 'Dead cell / deep discharge (≤2.9V)',
     "Flash under-voltage cell firmware and reconnect charging; if cell doesn't recover, replace pack",
     'Within 24 hrs', 'Depot Maintenance Technician', ['dead cell', 'deep discharge', 'under-voltage', 'undervoltage']),
    (CAT_ALL_BATTERY, 'Battery hardware fault (defective child part / cell soldering) or unresolved imbalance',
     'Replace battery pack', '24-48 hrs (subject to part availability)', 'Depot In-Charge',
     ['soldering', 'child part', 'hardware']),
    (CAT_HV, 'Battery HV cable/connector isolation (Battery-PDU)', 'Replace the HV cable/connector',
     'Within 24 hrs (safety-critical)', 'Depot Technician + EKA Field Engineer',
     ['hv cable', 'hv connector', 'pdu']),
    (CAT_HV, 'BMS ground isolation fault (<1MΩ)',
     'Investigate ground isolation; escalate to EKA immediately if reading stays below 1MΩ after inspection',
     'Immediate inspection; escalate same day', 'Depot Technician + EKA Field Engineer',
     ['ground isolation', 'insulation', 'isolation']),
    (CAT_HV, 'HVIL fault (Battery MSD)',
     'Reset the MSD and HV connection; escalate to EKA if the fault repeats on the same bus',
     'Within 24 hrs (safety-critical)', 'Depot Technician + EKA Field Engineer', ['hvil', 'msd']),
    (CAT_HV, 'DC-DC converter cable isolation (PDU-DCDC)', 'Replace the DC-DC converter cable',
     'Within 24 hrs (safety-critical)', 'Depot Technician + EKA Field Engineer', ['dc-dc', 'dcdc']),
    (CAT_HV, 'HV fault not resolved by reset/replace of cable or connector', 'Replace battery pack',
     '24-48 hrs (subject to part availability)', 'Depot In-Charge + EKA', []),
    (CAT_BMS_COMM, 'Loss of LV communication / LV coupler-connector fault (BMS-VCU)',
     'Clean and refit the LV coupler and connector', 'Within 24 hrs', 'Depot Maintenance Technician',
     ['lv communication', 'coupler']),
    (CAT_BMS_COMM, 'BMS wiring harness fault', 'Replace the BMS wiring harness', 'Within 24 hrs',
     'Depot Maintenance Technician', ['harness']),
    (CAT_BMS_COMM,
     'BMS connector fault (VCU, HVAC ECU, Traction Inverter, Charger, DC/DC, Dashboard, Telematics, ITS)',
     'Replace the affected BMS connector', 'Within 24 hrs', 'Depot Maintenance Technician', ['connector']),
]

# Project-specific playbooks, keyed by project (the log's ``depot``, case-insensitive).
# A project listed here gets its own "Playbook - <project>" sheet and its Next steps /
# Timeline / Responsible columns are filled from it; every other project uses PLAYBOOK.
# Rows have the same shape as PLAYBOOK entries:
#   (category, sub-category / trigger, next steps, timeline, responsible role, [keywords])
PROJECT_PLAYBOOKS = {}


def playbook_for(project):
    wanted = (project or '').strip().lower()
    for name, rows in PROJECT_PLAYBOOKS.items():
        if name.strip().lower() == wanted:
            return rows
    return PLAYBOOK


def has_custom_playbook(project):
    return playbook_for(project) is not PLAYBOOK


TRACKER_HEADERS = [
    'Date of Incidence reported',
    'Category of Incidence',
    'Sub-Category / Fault Detail\n(RCA)',
    'Vehicle number',
    'Vehicle size / model',
    'Depot',
    'Next steps for Incidence resolution',
    'Timeline for Incidence resolution',
    'Responsible person at Depot to ensure solution implementation',
    'Incidence successfully closed (Y/N)',
    'Solution Implemented for successful incidence closure\n(CAPA)',
]
TRACKER_WIDTHS = [14, 20, 48, 18, 18, 18, 50, 24, 32, 16, 40]

_DARK = '0F172A'
_ACCENT = '1E293B'
_HEADER_FILL = PatternFill(start_color=_DARK, end_color=_DARK, fill_type='solid')
_BAND_FILL = PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid')
_TOTAL_FILL = PatternFill(start_color='E2E8F0', end_color='E2E8F0', fill_type='solid')
_FONT_NAME = 'Calibri'
_HEADER_FONT = Font(name=_FONT_NAME, color='FFFFFF', bold=True, size=10)
_BODY_FONT = Font(name=_FONT_NAME, size=10, color='111827')
_BOLD_FONT = Font(name=_FONT_NAME, size=10, bold=True, color=_DARK)
_TITLE_FONT = Font(name=_FONT_NAME, size=16, bold=True, color=_DARK)
_SECTION_FONT = Font(name=_FONT_NAME, size=11, bold=True, color=_ACCENT)
_NOTE_FONT = Font(name=_FONT_NAME, size=9, italic=True, color='64748B')
_THIN = Side(style='thin', color='CBD5E1')
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_WRAP_TOP = Alignment(wrap_text=True, vertical='top')
_CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
_LEFT_CENTER = Alignment(horizontal='left', vertical='center', wrap_text=True)

_BAD_SHEET_CHARS = re.compile(r'[\[\]:*?/\\]')

# Tracker sheet columns that the summary formulas count against.
COL_CATEGORY = 'B'
COL_DEPOT = 'F'
COL_CLOSED = 'J'

CATEGORY_ROWS = TRACKER_CATEGORIES + [CAT_OTHER]


def categorize(alarm_type):
    """Map a log's alarm_type onto one of the tracker's four categories."""
    a = (alarm_type or '').lower().replace('_', ' ')
    if any(k in a for k in ('temp', 'overheat', 'thermal')):
        return CAT_HIGH_TEMP
    if any(k in a for k in ('insulation', 'isolation', 'hvil', 'hv ')) or a.strip() == 'hv':
        return CAT_HV
    if 'bms' in a and ('comm' in a or 'fault' in a):
        return CAT_BMS_COMM
    if 'communication' in a:
        return CAT_BMS_COMM
    if any(k in a for k in (
        'soc', 'voltage', 'imbalance', 'cell', 'charge', 'capacity', 'leakage', 'damage', 'battery',
    )):
        return CAT_ALL_BATTERY
    return CAT_OTHER


def _log_text(log):
    return ' '.join(filter(None, [
        log.cause, log.issue, log.solution, log.fault_code, log.observation, log.alarm_type,
    ])).lower().replace('_', ' ')


def match_playbook(log, category, playbook=PLAYBOOK):
    """Return the first playbook row in the category whose keyword appears in the log, else None."""
    text = _log_text(log)
    for row in playbook:
        if row[0] == category and any(k in text for k in row[5]):
            return row
    return None


def _is_closed(log):
    return 'Y' if log.status in ('resolved', 'closed') else 'N'


def _tracker_row(log, playbook=PLAYBOOK):
    category = categorize(log.alarm_type)
    play = match_playbook(log, category, playbook)
    timeline = play[3] if play else (
        f"By {log.target_closure_date:%d %b %Y}" if log.target_closure_date else ''
    )
    return [
        log.issue_reported_date,
        category,
        (log.cause or log.issue_summary or '').strip(),
        log.vehicle_number,
        log.vehicle_model or '',
        log.project_depot or log.depot or '',
        play[2] if play else '',
        timeline,
        log.owner or (play[4] if play else ''),
        _is_closed(log),
        (log.solution or '').strip(),
    ], category


def _sheet_name(base, used):
    name = _BAD_SHEET_CHARS.sub('-', base).strip()[:31] or 'Sheet'
    candidate, n = name, 2
    while candidate.lower() in used:
        suffix = f' ({n})'
        candidate = name[:31 - len(suffix)] + suffix
        n += 1
    used.add(candidate.lower())
    return candidate


def _q(sheet):
    return "'" + sheet.replace("'", "''") + "'"


def _lit(value):
    """Escape a value for use inside a double-quoted COUNTIFS criterion."""
    return str(value).replace('"', '""')


def _rng(sheet, col):
    return f"{_q(sheet)}!${col}$2:${col}$100000"


def _count(sheet, category=None, depot=None, closed=False):
    """COUNTIFS formula over a tracker sheet; no criteria counts every logged row."""
    crit = []
    if category:
        crit.append(f'{_rng(sheet, COL_CATEGORY)},"{_lit(category)}"')
    if depot:
        crit.append(f'{_rng(sheet, COL_DEPOT)},"{_lit(depot)}"')
    if closed:
        crit.append(f'{_rng(sheet, COL_CLOSED)},"Y"')
    if not crit:
        return f'COUNTA({_rng(sheet, COL_CATEGORY)})'
    return 'COUNTIFS(' + ','.join(crit) + ')'


def _header_row(ws, row, headings, height=34):
    for i, h in enumerate(headings, 1):
        cell = ws.cell(row=row, column=i, value=h)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.border = _BORDER
        cell.alignment = _LEFT_CENTER if i == 1 else _CENTER
    ws.row_dimensions[row].height = height


def _title_block(ws, title, subtitle, width):
    ws.sheet_view.showGridLines = False
    ws['A1'] = title
    ws['A1'].font = _TITLE_FONT
    ws.row_dimensions[1].height = 28
    ws['A2'] = subtitle
    ws['A2'].font = _NOTE_FONT
    if width > 1:
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=width)


def _style_rows(ws, first_row, last_row, ncols, bold_rows=(), pct_col=None, pct_rows=()):
    for r in range(first_row, last_row + 1):
        for c in range(1, ncols + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = _BORDER
            cell.font = _BOLD_FONT if (c == 1 or r in bold_rows) else _BODY_FONT
            cell.alignment = _LEFT_CENTER if c == 1 else _CENTER
            if r in bold_rows:
                cell.fill = _TOTAL_FILL
            elif (r - first_row) % 2 == 1:
                cell.fill = _BAND_FILL
            if c == pct_col or r in pct_rows:
                if c > 1:
                    cell.number_format = '0.0%'


def _widths(ws, ncols, first=34, other=18):
    ws.column_dimensions['A'].width = first
    for c in range(2, ncols + 1):
        ws.column_dimensions[get_column_letter(c)].width = other


# --- Tracker sheet -----------------------------------------------------------

def _build_tracker_sheet(wb, name, rows):
    ws = wb.create_sheet(title=name)
    ws.sheet_properties.tabColor = '2563EB'
    _header_row(ws, 1, TRACKER_HEADERS, height=48)
    for row in rows:
        append_row(ws, row)
    for r in range(2, ws.max_row + 1):
        ws.cell(row=r, column=1).number_format = 'DD-MMM-YYYY'
        for c in range(1, len(TRACKER_HEADERS) + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = _BODY_FONT
            cell.border = _BORDER
            cell.alignment = Alignment(wrap_text=True, vertical='top',
                                       horizontal='center' if c in (1, 10) else 'left')
            if r % 2 == 1:
                cell.fill = _BAND_FILL
    for i, w in enumerate(TRACKER_WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    last = max(ws.max_row, 2)
    ws.freeze_panes = 'B2'
    ws.auto_filter.ref = f"A1:{get_column_letter(len(TRACKER_HEADERS))}{last}"
    cat_dv = DataValidation(
        type='list', formula1='"' + ','.join(CATEGORY_ROWS) + '"', allow_blank=True)
    yn_dv = DataValidation(type='list', formula1='"Y,N"', allow_blank=True)
    ws.add_data_validation(cat_dv)
    ws.add_data_validation(yn_dv)
    cat_dv.add(f'{COL_CATEGORY}2:{COL_CATEGORY}{last}')
    yn_dv.add(f'{COL_CLOSED}2:{COL_CLOSED}{last}')


# --- Summary sheets ----------------------------------------------------------

def _category_matrix(ws, start_row, columns, first_heading):
    """Categories down, ``columns`` ([(heading, sheet, depot|None)]) across, then Total / Closed / Open / rate."""
    ncols = len(columns) + 2
    _header_row(ws, start_row, [first_heading] + [c[0] for c in columns] + ['Total'])

    r = start_row
    for cat in CATEGORY_ROWS:
        r += 1
        ws.cell(row=r, column=1, value=cat)
        for i, (_h, sheet, depot) in enumerate(columns, 2):
            ws.cell(row=r, column=i, value='=' + _count(sheet, category=cat, depot=depot))
        ws.cell(row=r, column=ncols, value=f'=SUM(B{r}:{get_column_letter(ncols - 1)}{r})')
    first_cat, last_cat = start_row + 1, r

    r += 1
    total_row = r
    ws.cell(row=r, column=1, value='Total Incidents Logged')
    for i in range(2, ncols + 1):
        col = get_column_letter(i)
        ws.cell(row=r, column=i, value=f'=SUM({col}{first_cat}:{col}{last_cat})')

    r += 1
    closed_row = r
    ws.cell(row=r, column=1, value='Closed (Y)')
    for i, (_h, sheet, depot) in enumerate(columns, 2):
        ws.cell(row=r, column=i, value='=' + _count(sheet, depot=depot, closed=True))
    ws.cell(row=r, column=ncols, value=f'=SUM(B{r}:{get_column_letter(ncols - 1)}{r})')

    r += 1
    open_row = r
    ws.cell(row=r, column=1, value='Open (N)')
    for i in range(2, ncols + 1):
        col = get_column_letter(i)
        ws.cell(row=r, column=i, value=f'={col}{total_row}-{col}{closed_row}')

    r += 1
    rate_row = r
    ws.cell(row=r, column=1, value='Closure Rate')
    for i in range(2, ncols + 1):
        col = get_column_letter(i)
        ws.cell(row=r, column=i, value=f'=IF({col}{total_row}=0,0,{col}{closed_row}/{col}{total_row})')

    _style_rows(ws, first_cat, r, ncols, bold_rows={total_row}, pct_rows={rate_row})
    return r


def _breakdown_table(ws, start_row, projects):
    """One row per project (subtotal) with indented depot rows beneath; categories across."""
    ncats = len(CATEGORY_ROWS)
    headings = ['Project / Depot'] + CATEGORY_ROWS + ['Total', 'Closed', 'Open', 'Closure Rate']
    _header_row(ws, start_row, headings)
    tot, clo, opn, rate = (get_column_letter(ncats + k) for k in (2, 3, 4, 5))

    def derived(r):
        ws.cell(row=r, column=ncats + 2, value=f'=SUM(B{r}:{get_column_letter(ncats + 1)}{r})')
        ws.cell(row=r, column=ncats + 4, value=f'={tot}{r}-{clo}{r}')
        ws.cell(row=r, column=ncats + 5, value=f'=IF({tot}{r}=0,0,{clo}{r}/{tot}{r})')

    r = start_row
    project_rows = []
    for project, sheet, depots in projects:
        r += 1
        pr = r
        project_rows.append(pr)
        ws.cell(row=pr, column=1, value=project)
        for depot in depots:
            r += 1
            ws.cell(row=r, column=1, value=f'      {depot}')
            for i, cat in enumerate(CATEGORY_ROWS, 2):
                ws.cell(row=r, column=i, value='=' + _count(sheet, category=cat, depot=depot))
            ws.cell(row=r, column=ncats + 3, value='=' + _count(sheet, depot=depot, closed=True))
            derived(r)
        first_depot, last_depot = pr + 1, r
        for i in range(2, ncats + 2):
            col = get_column_letter(i)
            ws.cell(row=pr, column=i, value=f'=SUM({col}{first_depot}:{col}{last_depot})')
        ws.cell(row=pr, column=ncats + 3, value=f'=SUM({clo}{first_depot}:{clo}{last_depot})')
        derived(pr)

    r += 1
    grand = r
    ws.cell(row=r, column=1, value='Grand Total')
    for i in list(range(2, ncats + 2)) + [ncats + 3]:
        col = get_column_letter(i)
        ws.cell(row=r, column=i, value='=' + '+'.join(f'{col}{p}' for p in project_rows))
    derived(r)

    ncols = len(headings)
    _style_rows(ws, start_row + 1, r, ncols, bold_rows=set(project_rows) | {grand}, pct_col=ncols)
    return r


def _build_overall_summary(wb, projects, period_label):
    ws = wb.create_sheet(title='Overall Summary', index=0)
    ws.sheet_properties.tabColor = _DARK
    ncols = len(CATEGORY_ROWS) + 5
    _title_block(ws, 'Incidence Resolution Tracker - Overall Summary',
                 f'Period: {period_label}   |   Generated {date.today():%d %b %Y}', ncols)

    ws.cell(row=4, column=1, value='Incidents by project').font = _SECTION_FONT
    last = _category_matrix(ws, 5, [(p, sheet, None) for p, sheet, _d in projects], 'Category')

    ws.cell(row=last + 3, column=1, value='Incidents by project and depot').font = _SECTION_FONT
    _breakdown_table(ws, last + 4, projects)

    _widths(ws, max(ncols, len(projects) + 2), first=36, other=17)
    ws.freeze_panes = 'B4'


def _build_project_summary(wb, name, project, sheet, depots, period_label):
    ws = wb.create_sheet(title=name)
    ws.sheet_properties.tabColor = '475569'
    multi = len(depots) > 1
    columns = [(d, sheet, d) for d in depots] if multi else [(project, sheet, None)]
    ncols = len(columns) + 2
    _title_block(ws, f'{project} - Summary',
                 f'Period: {period_label}   |   Generated {date.today():%d %b %Y}'
                 + (f'   |   {len(depots)} depots' if multi else ''), max(ncols, 4))
    ws.cell(row=4, column=1, value='Incidents by depot' if multi else 'Incidents by category').font = _SECTION_FONT
    _category_matrix(ws, 5, columns, 'Category')
    _widths(ws, max(ncols, 4), first=34, other=22)
    ws.freeze_panes = 'B6'


def _build_playbook_sheet(wb, name='Corrective Action Playbook', title=None, entries=None):
    ws = wb.create_sheet(title=name)
    ws.sheet_properties.tabColor = '94A3B8'
    _title_block(ws, title or 'Corrective Action Playbook',
                 'Standard instructions for the maintenance team - escalate to EKA/JTAC/Octillion '
                 'per the Timeline column if the fix does not hold.', 5)
    _header_row(ws, 4, ['Category', 'Sub-Category / Trigger',
                        'Standard Next Steps (Instruction to Maintenance Team)',
                        'Recommended Timeline', 'Responsible Role'], height=30)
    for n, entry in enumerate(PLAYBOOK if entries is None else entries):
        r = 5 + n
        for c, v in enumerate(entry[:5], 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.font = _BOLD_FONT if c == 1 else _BODY_FONT
            cell.alignment = _WRAP_TOP
            cell.border = _BORDER
            if n % 2 == 1:
                cell.fill = _BAND_FILL
    for col, w in zip('ABCDE', (26, 48, 64, 30, 32)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = 'A5'


def build_incidence_tracker_xlsx(queryset, period_label=''):
    """Return the tracker workbook for ``queryset`` as bytes.

    Sheets: Overall Summary, a Summary per project (split by depot when a project
    has several), a Tracker per project, and the Playbook.
    """
    by_project = {}
    for log in queryset.order_by('issue_reported_date', 'id'):
        project = (log.depot or '').strip() or 'Unassigned'
        row, _cat = _tracker_row(log, playbook_for(project))
        by_project.setdefault(project, []).append(row)

    wb = Workbook()
    wb.remove(wb.active)

    used = {'overall summary', 'corrective action playbook'}
    plan = []  # (project, summary sheet, tracker sheet, depots)
    for project in sorted(by_project, key=str.lower):
        depots = sorted({r[5] for r in by_project[project] if r[5]}, key=str.lower) or [project]
        plan.append((project, _sheet_name(f'Summary - {project}', used),
                     _sheet_name(f'Tracker - {project}', used), depots))

    period_label = period_label or 'All dates'
    _build_overall_summary(wb, [(p, t, d) for p, _s, t, d in plan], period_label)
    for project, summary_sheet, tracker_sheet, depots in plan:
        _build_project_summary(wb, summary_sheet, project, tracker_sheet, depots, period_label)
    for project, _s, tracker_sheet, _d in plan:
        _build_tracker_sheet(wb, tracker_sheet, by_project[project])
    _build_playbook_sheet(wb)
    for project, _s, _t, _d in plan:
        if has_custom_playbook(project):
            _build_playbook_sheet(
                wb, _sheet_name(f'Playbook - {project}', used), f'{project} - Corrective Action Playbook',
                playbook_for(project))

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
