"""
Builders and registry for the Battery Intervention Report downloads.

Every download on the report is produced by a background job (see
``reports.tasks``) so the user never waits on the page: the builder runs, the
file is stored, and a bell notification links to it. ``REPORT_TYPES`` maps the
``report_type`` of a :class:`~reports.models.report_export_job.ReportExportJob`
to its builder, file type and wording.
"""
import io

from django.db.models import Avg, Count, Q, Sum
from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from reports.incidence_tracker import _header_row, build_incidence_tracker_xlsx
from reports.xlsx_safe import append_row
from vehicle.alarm_types import alarm_label
from reports.summary_report import build_summary_xlsx
from vehicle.service import intervention_export
from vehicle.models.capa_action import CAPAAction
from vehicle.models.lesson_learned import LessonsLearned
from vehicle.models.risk_assesment import RiskAssessment

XLSX_CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


# ---------------------------------------------------------------------------
# Full-detail Excel
# ---------------------------------------------------------------------------



def _write_xlsx_sheet(wb, title, headers, rows, autofilter=False):
    """Add a sheet to the workbook with a styled header row, the given data
    rows, sane column widths, and a frozen header — shared by every section
    of the full-detail export so they render consistently.
    """
    ws = wb.create_sheet(title=title[:31])  # Excel sheet-name limit
    # Same header look (dark navy fill, white bold text) as the Summary and Tracker workbooks.
    _header_row(ws, 1, headers, height=30)
    ws.freeze_panes = 'A2'

    for row in rows:
        append_row(ws, row)

    widths = [len(str(h)) for h in headers]
    for row in rows:
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(str(val)) if val is not None else 0)
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 60)
    if autofilter and rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"

    return ws


def build_full_detail_xlsx(qs):
    """Logs, CAPA actions, risk assessments and vehicle summary, one sheet each; returns .xlsx bytes."""
    qs = qs.select_related('reported_by', 'acknowledged_by').prefetch_related('capa_actions', 'work_logs').order_by('-issue_reported_date')

    wb = Workbook()
    wb.remove(wb.active)  # drop the default blank sheet

    # Sheet 1 — Intervention Logs
    log_rows = []
    for log in qs:
        try:
            rpn = log.risk_assessment.rpn_score
        except RiskAssessment.DoesNotExist:
            rpn = ''
        log_rows.append([
            log.issue_id,
            log.issue_reported_date.strftime('%Y-%m-%d') if log.issue_reported_date else '',
            log.vehicle_number,
            log.depot,
            log.get_severity_display(),
            log.get_status_display(),
            alarm_label(log.alarm_type),
            log.issue or '',
            log.cause or '',
            log.solution or '',
            log.downtime_hours or '',
            log.reported_by.get_full_name() if log.reported_by else '',
            log.resolved_by or '',
            *intervention_export.columns(log),
            rpn,
            log.remarks or '',
        ])
    _write_xlsx_sheet(wb, 'Intervention Logs', [
        'Issue ID', 'Reported Date', 'Vehicle', 'Depot', 'Severity', 'Status',
        'Alarm Type', 'Issue', 'Cause', 'Solution', 'Downtime (hrs)',
        'Reported By', 'Resolved By', *intervention_export.HEADERS, 'RPN Score', 'Remarks',
    ], log_rows)

    # Sheet 2 — CAPA Actions
    all_capas = CAPAAction.objects.filter(intervention__in=qs).select_related('intervention').order_by('intervention__issue_id')
    capa_rows = [
        [
            capa.intervention.issue_id,
            capa.intervention.vehicle_number,
            capa.get_action_type_display(),
            capa.action_description,
            capa.owner,
            capa.due_date.strftime('%Y-%m-%d') if capa.due_date else '',
            capa.completion_date.strftime('%Y-%m-%d') if capa.completion_date else '',
            capa.get_status_display(),
            capa.get_verification_30_day_display() if capa.needs_effectiveness_checks else 'N/A',
            capa.get_verification_60_day_display() if capa.needs_effectiveness_checks else 'N/A',
            capa.get_verification_90_day_display() if capa.needs_effectiveness_checks else 'N/A',
            'Yes' if capa.requires_change_control else 'No',
            capa.verification_notes or '',
        ]
        for capa in all_capas
    ]
    _write_xlsx_sheet(wb, 'CAPA Actions', [
        'Issue ID', 'Vehicle', 'Action Type', 'Description', 'Owner',
        'Due Date', 'Completion Date', 'Status',
        '30-Day Verification', '60-Day Verification', '90-Day Verification',
        'Requires Change Control', 'Verification Notes',
    ], capa_rows)

    # Sheet 3 — Risk Assessments
    all_risks = RiskAssessment.objects.filter(intervention__in=qs).select_related('intervention').order_by('intervention__issue_id')
    risk_rows = [
        [
            risk.intervention.issue_id,
            risk.intervention.vehicle_number,
            risk.hazard_type,
            risk.hazard_scope or '',
            risk.likelihood,
            risk.severity,
            risk.detectability,
            risk.rpn_score,
            risk.current_controls or '',
            risk.detection_gap or '',
            'Yes' if risk.regulatory_notification_required else 'No',
            'Yes' if risk.insurance_notification_required else 'No',
        ]
        for risk in all_risks
    ]
    _write_xlsx_sheet(wb, 'Risk Assessments', [
        'Issue ID', 'Vehicle', 'Hazard Type', 'Hazard Scope',
        'Likelihood', 'Severity', 'Detectability', 'RPN Score',
        'Current Controls', 'Detection Gap',
        'Regulatory Notification', 'Insurance Notification',
    ], risk_rows)

    # Sheet 4 — Vehicle Summary
    vehicle_stats = (
        qs.values('vehicle_number')
        .annotate(
            total=Count('id'),
            critical=Count('id', filter=Q(severity='critical')),
            high=Count('id', filter=Q(severity='high')),
            open_count=Count('id', filter=Q(status='open')),
            avg_dt=Avg('downtime_hours'),
            sum_dt=Sum('downtime_hours'),
        )
        .order_by('-total')
    )
    vehicle_rows = [
        [
            v['vehicle_number'],
            v['total'],
            v['critical'],
            v['high'],
            v['open_count'],
            round(v['avg_dt'] or 0, 1),
            round(v['sum_dt'] or 0, 1),
        ]
        for v in vehicle_stats
    ]
    _write_xlsx_sheet(wb, 'Vehicle Summary', [
        'Vehicle No.', 'Total Issues', 'Critical', 'High', 'Open', 'Avg Downtime (hrs)', 'Total Downtime (hrs)',
    ], vehicle_rows)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def _period_label(filters):
    date_from, date_to = filters.get('date_from', ''), filters.get('date_to', '')
    if date_from or date_to:
        return f"{date_from or 'start'} to {date_to or 'today'}"
    return 'All dates'


def _build_tracker(qs, filters):
    return build_incidence_tracker_xlsx(qs, _period_label(filters))


REPORT_TYPES = {
    'incidence_tracker': {
        'label': 'Incidence Resolution Tracker',
        'build': _build_tracker,
        'ext': 'xlsx',
        'content_type': XLSX_CONTENT_TYPE,
        'filename': 'incidence_resolution_tracker',
    },
    'full_detail': {
        'label': 'Full detail report',
        'build': lambda qs, filters: build_full_detail_xlsx(qs),
        'ext': 'xlsx',
        'content_type': XLSX_CONTENT_TYPE,
        'filename': 'battery_intervention_full',
    },
    'summary': {
        'label': 'Summary report',
        'build': lambda qs, filters: build_summary_xlsx(qs, _period_label(filters)),
        'ext': 'xlsx',
        'content_type': XLSX_CONTENT_TYPE,
        'filename': 'battery_intervention_summary',
    },
    # Not Battery Intervention downloads: built from the DTC events API (see vehicle.dtc_alerts_export).
    # 'build_job' takes the whole job and returns (bytes, row_count); 'file_name' names the download after
    # the project and period; 'download_url' / 'failed_url' keep the bell notification inside the DTC
    # Alerts page (and that page's access).
    'dtc_daywise': {
        'label': 'DTC alerts day-wise detailed report',
        'build_job': lambda job: _build_dtc('build_dtc_daywise', job),
        'file_name': lambda job: _dtc_file_name(job, 'detailed'),
        'ext': 'xlsx',
        'content_type': XLSX_CONTENT_TYPE,
        'filename': 'dtc_alerts_daywise_detailed',
        'download_url': 'vehicle:vehicle_alerts_export_download',
        'failed_url': 'vehicle:vehicle_alerts',
        'ready_text': 'The {label} covering {rows} alert event(s) is ready. Click here to download.',
        'failed_text': 'The {label} could not be generated. Open DTC Alerts to try again.',
    },
    'dtc_daywise_summary': {
        'label': 'DTC alerts day-wise summarised report',
        'build_job': lambda job: _build_dtc('build_dtc_summarised', job),
        'file_name': lambda job: _dtc_file_name(job, 'summarised'),
        'ext': 'xlsx',
        'content_type': XLSX_CONTENT_TYPE,
        'filename': 'dtc_alerts_daywise_summary',
        'download_url': 'vehicle:vehicle_alerts_export_download',
        'failed_url': 'vehicle:vehicle_alerts',
        'ready_text': 'The {label} covering {rows} alert event(s) is ready. Click here to download.',
        'failed_text': 'The {label} could not be generated. Open DTC Alerts to try again.',
    },
}


def _build_dtc(builder, job):
    from vehicle import dtc_alerts_export
    return getattr(dtc_alerts_export, builder)(job)


def _dtc_file_name(job, mode):
    from vehicle.dtc_alerts_export import file_name
    return file_name(job, mode)


# Report types built by their own job (and listed under their own page), not from intervention logs.
JOB_BUILT_TYPES = frozenset(key for key, spec in REPORT_TYPES.items() if 'build_job' in spec)
