import csv
import json
import io
from collections import defaultdict
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Avg, Case, Count, F, FloatField, IntegerField, Max, Min, Q, Sum, When
from django.db.models.functions import TruncMonth, TruncWeek
from django.core.files.storage import default_storage
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from reports.models.report_export_job import ReportExportJob
from reports.report_exports import JOB_BUILT_TYPES, REPORT_TYPES
from reports.tasks import enqueue_report_export
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from vehicle.service.intervention_rules import alarm_filter_options, alarm_filter_q, alarm_label, normalise_alarm
from vehicle.models.capa_action import CAPAAction
from vehicle.service import intervention_export as export_columns
from vehicle.models.risk_assesment import RiskAssessment
from vehicle.models.lesson_learned import LessonsLearned

__all__ = [
    'battery_intervention_report',
    'report_export_start',
    'report_export_status',
    'report_export_download',
    'battery_intervention_vehicle_api',
    'battery_intervention_drilldown_api',
    'battery_intervention_bulk_status_update',
    'battery_intervention_logs_partial',
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _apply_filters(qs, request):
    """Apply common GET filters to a BatteryInterventionLog queryset."""
    status_filter   = request.GET.get('status', '').strip()
    severity_filter = request.GET.get('severity', '').strip()
    alarm_filter    = request.GET.get('alarm_type', '').strip()
    date_from       = request.GET.get('date_from', '').strip()
    date_to         = request.GET.get('date_to', '').strip()
    search          = request.GET.get('search', '').strip()
    vehicle         = request.GET.get('vehicle', '').strip()
    project         = request.GET.get('project', '').strip()

    if project:
        qs = qs.filter(depot__iexact=project)     # a log's project is stored in ``depot``
    if status_filter:
        # Supports a single value ("open") or comma-separated multiple
        # ("resolved,closed") — the latter powers the "Resolved / Closed"
        # KPI card, which represents two statuses at once.
        statuses = [s.strip() for s in status_filter.split(',') if s.strip()]
        qs = qs.filter(status__in=statuses)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if alarm_filter:
        qs = qs.filter(alarm_filter_q(alarm_filter))
    if date_from:
        qs = qs.filter(issue_reported_date__gte=date_from)
    if date_to:
        qs = qs.filter(issue_reported_date__lte=date_to)
    if vehicle:
        qs = qs.filter(vehicle_number__icontains=vehicle)
    if search:
        qs = qs.filter(
            Q(issue_id__icontains=search)
            | Q(vehicle_number__icontains=search)
            | Q(depot__icontains=search)
            | Q(project_depot__icontains=search)
            | Q(vehicle_model__icontains=search)
            | Q(issue__icontains=search)
            | Q(reported_by__username__icontains=search)
            | Q(reported_by__first_name__icontains=search)
            | Q(reported_by__last_name__icontains=search)
        )
    return qs


def _safe_pct(a, b):
    return round(a / b * 100, 1) if b else 0


def _order_by_date_then_severity(qs):
    """Newest issues first; within the same date, most critical first.
    Severity is a CharField ('low'/'medium'/.../'critical') so a plain
    order_by would sort alphabetically -- rank it explicitly instead.
    """
    severity_rank = Case(
        When(severity='critical', then=4),
        When(severity='high', then=3),
        When(severity='medium', then=2),
        When(severity='low', then=1),
        default=0,
        output_field=IntegerField(),
    )
    return qs.annotate(_severity_rank=severity_rank).order_by(
        '-issue_reported_date', '-_severity_rank'
    )


def _paginate_logs(filtered_qs, request, per_page=25):
    """Paginate a filtered BatteryInterventionLog queryset and build the
    compact page-range + query-string context shared by the full report page
    and the AJAX logs-table partial.
    """
    paginator = Paginator(filtered_qs, per_page)
    page_num  = request.GET.get('page', 1)
    page_obj  = paginator.get_page(page_num)

    # Force-evaluate so prefetch_related runs on the actual page slice
    # (prefetch_related silently no-ops on an unevaluated sliced queryset).
    page_obj.object_list = list(page_obj.object_list)

    current    = page_obj.number
    num_pages  = paginator.num_pages
    delta      = 2  # pages on each side of current
    page_range = {
        'left':   list(range(max(1, current - delta), current)),
        'right':  list(range(current + 1, min(num_pages + 1, current + delta + 1))),
        'show_left_ellipsis':  (current - delta) > 2,
        'show_right_ellipsis': (current + delta) < num_pages - 1,
    }

    # Preserve all current GET params except 'page' for paginator links
    params = request.GET.copy()
    params.pop('page', None)
    query_string = params.urlencode()

    return page_obj, page_range, paginator.num_pages, query_string


# ---------------------------------------------------------------------------
# AJAX: logs table only — powers the clickable KPI cards / status pills /
# pagination without a full page reload. Deliberately skips the heavy
# analytics (charts, pivots, CAPA/risk aggregates) that the main view builds.
# ---------------------------------------------------------------------------

@login_required
def battery_intervention_logs_partial(request):
    base_qs = BatteryInterventionLog.objects.select_related(
        'reported_by', 'last_updated_by'
    ).prefetch_related('capa_actions', 'attachments')

    filtered_qs = _order_by_date_then_severity(_apply_filters(base_qs, request))
    total = filtered_qs.count()

    page_obj, page_range, total_pages, query_string = _paginate_logs(filtered_qs, request)

    table_html = render_to_string('reports/_battery_intervention_logs_table.html', {
        'page_obj': page_obj,
        'page_range': page_range,
        'total_pages': total_pages,
        'query_string': query_string,
        'is_staff': request.user.is_staff,
    }, request=request)

    if page_obj.paginator.count:
        count_html = (
            f'Showing <span class="font-semibold text-gray-800">'
            f'{page_obj.start_index()}–{page_obj.end_index()}</span> '
            f'of <span class="font-semibold text-gray-800">{total}</span> log(s)'
        )
    else:
        count_html = 'Showing <span class="font-semibold text-gray-800">0</span> log(s)'

    return JsonResponse({'table_html': table_html, 'count_html': count_html, 'total': total})


# ---------------------------------------------------------------------------
# Main report view
# ---------------------------------------------------------------------------

@login_required
def battery_intervention_report(request):
    spv = request.session.get('selected_project')


    # ── Base queryset — ALL projects (no depot/spv filter) ─────────────────
    base_qs = BatteryInterventionLog.objects.select_related(
        'reported_by', 'last_updated_by'
    ).prefetch_related('capa_actions', 'attachments')

    filtered_qs = _apply_filters(base_qs, request)

    # ── KPI Summary ────────────────────────────────────────────────────────
    total         = filtered_qs.count()
    open_count    = filtered_qs.filter(status='open').count()
    acknowledged  = filtered_qs.filter(status='acknowledged').count()
    in_progress   = filtered_qs.filter(status='in_progress').count()
    resolved      = filtered_qs.filter(status='resolved').count()
    closed        = filtered_qs.filter(status='closed').count()
    critical      = filtered_qs.filter(severity='critical').count()
    high          = filtered_qs.filter(severity='high').count()
    avg_downtime  = filtered_qs.aggregate(v=Avg('downtime_hours'))['v'] or 0

    # ── Vehicle Problem Ranking (top offenders) ────────────────────────────
    vehicle_stats = (
        filtered_qs
        .values('vehicle_number')
        .annotate(
            total_issues=Count('id'),
            critical_issues=Count('id', filter=Q(severity='critical')),
            high_issues=Count('id', filter=Q(severity='high')),
            open_issues=Count('id', filter=Q(status='open')),
            avg_downtime=Avg('downtime_hours'),
            total_downtime=Sum('downtime_hours'),
        )
        .order_by('-total_issues', '-critical_issues')[:20]
    )

    # ── Severity Breakdown ─────────────────────────────────────────────────
    severity_data = (
        filtered_qs
        .values('severity')
        .annotate(count=Count('id'))
        .order_by('severity')
    )
    severity_map   = {d['severity']: d['count'] for d in severity_data}
    severity_chart = {
        'labels': ['Low', 'Medium', 'High', 'Critical'],
        'values': [
            severity_map.get('low', 0),
            severity_map.get('medium', 0),
            severity_map.get('high', 0),
            severity_map.get('critical', 0),
        ],
        'colors': ['#22c55e', '#f59e0b', '#fb923c', '#ef4444'],
    }

    # ── Status Breakdown ───────────────────────────────────────────────────
    status_data = (
        filtered_qs
        .values('status')
        .annotate(count=Count('id'))
        .order_by('status')
    )
    status_map   = {d['status']: d['count'] for d in status_data}
    status_chart = {
        'labels': ['Open', 'Acknowledged', 'In Progress', 'Under Review', 'Resolved', 'Closed'],
        'values': [
            status_map.get('open', 0),
            status_map.get('acknowledged', 0),
            status_map.get('in_progress', 0),
            status_map.get('under_review', 0),
            status_map.get('resolved', 0),
            status_map.get('closed', 0),
        ],
        'colors': ['#ef4444', '#38bdf8', '#f59e0b', '#a78bfa', '#22c55e', '#9ca3af'],
    }

    # ── Monthly trend ──────────────────────────────────────────────────────
    monthly_trend = (
        filtered_qs
        .annotate(month=TruncMonth('issue_reported_date'))
        .values('month')
        .annotate(
            total=Count('id'),
            critical=Count('id', filter=Q(severity='critical')),
            resolved=Count('id', filter=Q(status__in=['resolved', 'closed'])),
        )
        .order_by('month')
    )
    trend_chart = {
        'months': [d['month'].strftime('%b %Y') for d in monthly_trend if d['month']],
        'total':    [d['total']    for d in monthly_trend if d['month']],
        'critical': [d['critical'] for d in monthly_trend if d['month']],
        'resolved': [d['resolved'] for d in monthly_trend if d['month']],
    }

    # ── Alarm type breakdown ───────────────────────────────────────────────
    alarm_stats = (
        filtered_qs
        .exclude(alarm_type__isnull=True)
        .exclude(alarm_type='')
        .values('alarm_type')
        .annotate(count=Count('id'))
        .order_by('-count')[:10]
    )

    # ── RCA category breakdown ─────────────────────────────────────────────
    rca_stats = (
        filtered_qs
        .exclude(rca_category__isnull=True)
        .values('rca_category')
        .annotate(count=Count('id'))
        .order_by('-count')
    )

    # ── CAPA summary ───────────────────────────────────────────────────────
    capa_qs = CAPAAction.objects.filter(intervention__in=filtered_qs)
    capa_total    = capa_qs.count()
    capa_open     = capa_qs.filter(status='open').count()
    capa_overdue  = capa_qs.filter(status='overdue').count()
    capa_verified = capa_qs.filter(status='verified').count()
    capa_closed   = capa_qs.filter(status='closed').count()

    # ── Risk Assessment summary ────────────────────────────────────────────
    risk_qs = RiskAssessment.objects.filter(intervention__in=filtered_qs)
    risk_total    = risk_qs.count()
    risk_avg_rpn  = risk_qs.aggregate(v=Avg('rpn_score'))['v'] or 0
    risk_max_rpn  = risk_qs.aggregate(v=Max('rpn_score'))['v'] or 0
    risk_high_rpn = risk_qs.filter(rpn_score__gte=100).count()   # RPN ≥ 100 = high
    risk_reg_notif = risk_qs.filter(regulatory_notification_required=True).count()

    # ── Lessons Learned ────────────────────────────────────────────────────
    lessons_qs    = LessonsLearned.objects.filter(intervention__in=filtered_qs)
    avg_detect    = lessons_qs.aggregate(v=Avg('time_to_detect_hours'))['v'] or 0
    avg_resolve   = lessons_qs.aggregate(v=Avg('time_to_resolve_hours'))['v'] or 0
    recurring     = lessons_qs.filter(recurrence_count__gt=0).count()

    # ── Vehicle chart (bar – top 15) ───────────────────────────────────────
    vehicle_chart = {
        'vehicles':   [v['vehicle_number'] for v in vehicle_stats[:15]],
        'totals':     [v['total_issues']   for v in vehicle_stats[:15]],
        'criticals':  [v['critical_issues'] for v in vehicle_stats[:15]],
        'downtimes':  [round(v['total_downtime'] or 0, 1) for v in vehicle_stats[:15]],
    }

    # ── PIVOT: By Reporter (who submitted the most issues) ─────────────────
    reporter_raw = (
        filtered_qs
        .exclude(reported_by__isnull=True)
        .values(
            'reported_by__id',
            'reported_by__first_name',
            'reported_by__last_name',
            'reported_by__username',
        )
        .annotate(
            total=Count('id'),
            low=Count('id',      filter=Q(severity='low')),
            medium=Count('id',   filter=Q(severity='medium')),
            high=Count('id',     filter=Q(severity='high')),
            critical=Count('id', filter=Q(severity='critical')),
            open_cnt=Count('id', filter=Q(status='open')),
            resolved_cnt=Count('id', filter=Q(status__in=['resolved', 'closed'])),
            avg_dt=Avg('downtime_hours'),
        )
        .order_by('-total')
    )
    reporter_pivot = []
    for r in reporter_raw:
        name = (
            f"{r['reported_by__first_name']} {r['reported_by__last_name']}".strip()
            or r['reported_by__username']
            or 'Unknown'
        )
        reporter_pivot.append({
            'name':     name,
            'total':    r['total'],
            'low':      r['low'],
            'medium':   r['medium'],
            'high':     r['high'],
            'critical': r['critical'],
            'open':     r['open_cnt'],
            'resolved': r['resolved_cnt'],
            'avg_dt':   round(r['avg_dt'] or 0, 1),
        })

    # ── PIVOT: By Resolver (who fixed the most) ────────────────────────────
    resolver_raw = (
        filtered_qs
        .exclude(resolved_by__isnull=True)
        .exclude(resolved_by='')
        .values('resolved_by')
        .annotate(
            total=Count('id'),
            low=Count('id',      filter=Q(severity='low')),
            medium=Count('id',   filter=Q(severity='medium')),
            high=Count('id',     filter=Q(severity='high')),
            critical=Count('id', filter=Q(severity='critical')),
            avg_dt=Avg('downtime_hours'),
        )
        .order_by('-total')
    )
    resolver_pivot = [
        {
            'name':     r['resolved_by'],
            'total':    r['total'],
            'low':      r['low'],
            'medium':   r['medium'],
            'high':     r['high'],
            'critical': r['critical'],
            'avg_dt':   round(r['avg_dt'] or 0, 1),
        }
        for r in resolver_raw
    ]

    # ── PIVOT: By Vehicle (detailed) ───────────────────────────────────────
    vehicle_pivot = [
        {
            'vehicle':  v['vehicle_number'],
            'total':    v['total_issues'],
            'low':      0,   # computed below
            'medium':   0,
            'high':     v['high_issues'],
            'critical': v['critical_issues'],
            'open':     v['open_issues'],
            'resolved': v['total_issues'] - v['open_issues'],
            'avg_dt':   round(v['avg_downtime'] or 0, 1),
            'total_dt': round(v['total_downtime'] or 0, 1),
        }
        for v in vehicle_stats
    ]
    # Fill low/medium per vehicle with a second pass query
    vehicle_sev = (
        filtered_qs
        .values('vehicle_number', 'severity')
        .annotate(cnt=Count('id'))
    )
    veh_sev_map = {}
    for row in vehicle_sev:
        veh_sev_map.setdefault(row['vehicle_number'], {})[row['severity']] = row['cnt']
    for vp in vehicle_pivot:
        sev = veh_sev_map.get(vp['vehicle'], {})
        vp['low']    = sev.get('low', 0)
        vp['medium'] = sev.get('medium', 0)

    # Project (the log's ``depot`` field) each vehicle belongs to; a vehicle logged under
    # more than one project lists them all.
    veh_projects = {}
    for row in filtered_qs.values('vehicle_number', 'depot').distinct():
        if row['depot']:
            veh_projects.setdefault(row['vehicle_number'], set()).add(row['depot'])
    for vp in vehicle_pivot:
        vp['project'] = ', '.join(sorted(veh_projects.get(vp['vehicle'], ()), key=str.lower)) or '—'

    # ── PIVOT: By Month ────────────────────────────────────────────────────
    monthly_pivot = []
    for d in monthly_trend:
        if d['month']:
            monthly_pivot.append({
                'month':    d['month'].strftime('%b %Y'),
                'total':    d['total'],
                'critical': d['critical'],
                'resolved': d['resolved'],
                'open':     d['total'] - d['resolved'],
            })

    # ── PIVOT: By Date (daily log count + reporter breakdown) ──────────────
    # Step 1 — per-day totals
    daily_raw = (
        filtered_qs
        .values('issue_reported_date')
        .annotate(
            total=Count('id'),
            critical=Count('id', filter=Q(severity='critical')),
            high=Count('id',     filter=Q(severity='high')),
            medium=Count('id',   filter=Q(severity='medium')),
            low=Count('id',      filter=Q(severity='low')),
            open_cnt=Count('id', filter=Q(status='open')),
            resolved_cnt=Count('id', filter=Q(status__in=['resolved', 'closed'])),
        )
        .order_by('-issue_reported_date')
    )

    # Step 2 — per-day per-reporter breakdown
    daily_reporter_raw = (
        filtered_qs
        .exclude(reported_by__isnull=True)
        .values(
            'issue_reported_date',
            'reported_by__id',
            'reported_by__first_name',
            'reported_by__last_name',
            'reported_by__username',
        )
        .annotate(
            count=Count('id'),
            critical=Count('id', filter=Q(severity='critical')),
            high=Count('id',     filter=Q(severity='high')),
        )
        .order_by('issue_reported_date', '-count')
    )

    # Build a lookup: date → list of reporters
    _dr_map: dict = {}
    for r in daily_reporter_raw:
        dt = r['issue_reported_date']
        name = (
            f"{r['reported_by__first_name']} {r['reported_by__last_name']}".strip()
            or r['reported_by__username']
            or 'Unknown'
        )
        _dr_map.setdefault(dt, []).append({
            'name':     name,
            'count':    r['count'],
            'critical': r['critical'],
            'high':     r['high'],
        })

    date_pivot = []
    for d in daily_raw:
        dt = d['issue_reported_date']
        if not dt:
            continue
        date_pivot.append({
            'date':      dt.strftime('%d %b %Y'),
            'date_iso':  dt.isoformat(),          # YYYY-MM-DD for sorting
            'weekday':   dt.strftime('%a'),
            'total':     d['total'],
            'critical':  d['critical'],
            'high':      d['high'],
            'medium':    d['medium'],
            'low':       d['low'],
            'open':      d['open_cnt'],
            'resolved':  d['resolved_cnt'],
            'reporters': _dr_map.get(dt, []),
        })


    # ── Filter choices ─────────────────────────────────────────────────────
    # (stored value, display name) pairs: the full alarm list plus any free-text values in the data
    all_alarms = alarm_filter_options(
        base_qs
        .exclude(alarm_type__isnull=True).exclude(alarm_type='')
        .values_list('alarm_type', flat=True)
        .distinct()
    )

    # Projects that have interventions, for the Project filter
    project_choices = sorted(
        {name.strip() for name in base_qs.order_by().values_list('depot', flat=True).distinct() if name and name.strip()},
        key=str.lower)

    # ── Pagination (25 rows per page) — sorted by date, then criticality ───
    table_qs = _order_by_date_then_severity(filtered_qs)
    page_obj, page_range, total_pages, query_string = _paginate_logs(table_qs, request)

    under_review = filtered_qs.filter(status='under_review').count()

    context = {
        'spv': spv,
        # KPIs
        'total': total,
        'open_count': open_count,
        'acknowledged': acknowledged,
        'in_progress': in_progress,
        'under_review': under_review,
        'resolved': resolved,
        'closed': closed,
        'critical': critical,
        'high': high,
        'avg_downtime': round(avg_downtime, 1),
        'open_pct':    _safe_pct(open_count, total),
        'resolved_pct': _safe_pct(resolved + closed, total),
        'critical_pct': _safe_pct(critical, total),
        # Pagination — 25 rows per page
        'page_obj': page_obj,
        'page_range': page_range,
        'total_pages': total_pages,
        'query_string': query_string,
        'vehicle_stats': vehicle_stats,
        'alarm_stats': alarm_stats,
        'rca_stats': rca_stats,
        # CAPA
        'capa_total': capa_total,
        'capa_open': capa_open,
        'capa_overdue': capa_overdue,
        'capa_verified': capa_verified,
        'capa_closed': capa_closed,
        # Risk
        'risk_total': risk_total,
        'risk_avg_rpn': round(risk_avg_rpn, 1),
        'risk_max_rpn': risk_max_rpn,
        'risk_high_rpn': risk_high_rpn,
        'risk_reg_notif': risk_reg_notif,
        # Lessons
        'avg_detect': round(avg_detect, 1),
        'avg_resolve': round(avg_resolve, 1),
        'recurring': recurring,
        # Charts (serialised)
        'severity_chart_json': json.dumps(severity_chart),
        'status_chart_json':   json.dumps(status_chart),
        'trend_chart_json':    json.dumps(trend_chart),
        'vehicle_chart_json':  json.dumps(vehicle_chart),
        # Pivot data
        'reporter_pivot_json': json.dumps(reporter_pivot),
        'resolver_pivot_json': json.dumps(resolver_pivot),
        'vehicle_pivot_json':  json.dumps(vehicle_pivot),
        'monthly_pivot_json':  json.dumps(monthly_pivot),
        'date_pivot_json':     json.dumps(date_pivot),

        # Filter state
        'status_filter':   request.GET.get('status', ''),
        'severity_filter': request.GET.get('severity', ''),
        'alarm_filter':    normalise_alarm(request.GET.get('alarm_type', '')),
        'date_from':       request.GET.get('date_from', ''),
        'date_to':         request.GET.get('date_to', ''),
        'search':          request.GET.get('search', ''),
        'vehicle_filter':  request.GET.get('vehicle', ''),
        'project_filter':  request.GET.get('project', '').strip(),
        'project_choices': project_choices,
        # Choices
        'status_choices':   BatteryInterventionLog._meta.get_field('status').choices,
        'severity_choices': BatteryInterventionLog._meta.get_field('severity').choices,
        'all_alarms': all_alarms,

        # Admin-only control: bulk status change (auto-close rule is
        # configured from Django admin only — see InterventionAutoCloseRule)
        'is_staff': request.user.is_staff,
    }
    return render(request, 'reports/battery_intervention_report.html', context)


# ---------------------------------------------------------------------------
# API — interventions for a specific vehicle (used by the modal)
# ---------------------------------------------------------------------------

@login_required
def battery_intervention_vehicle_api(request):
    """Return all BatteryInterventionLog entries for a given vehicle_number as JSON."""
    vehicle_number = request.GET.get('vehicle', '').strip()
    if not vehicle_number:
        return JsonResponse({'error': 'vehicle parameter required'}, status=400)

    qs = BatteryInterventionLog.objects.select_related('reported_by', 'acknowledged_by').prefetch_related('capa_actions', 'work_logs').filter(
        vehicle_number__iexact=vehicle_number
    ).order_by('-issue_reported_date')

    logs = _serialize_logs(qs)
    return JsonResponse({'vehicle': vehicle_number, 'count': len(logs), 'logs': logs})


@login_required
def battery_intervention_drilldown_api(request):
    """
    Generic drilldown API: filter by reporter / resolver / vehicle / month / severity / status.
    GET params:
        filter_type = reporter | resolver | vehicle | month | severity | status
        filter_value = <name, month string, severity label, or status label>
    """
    ftype  = request.GET.get('filter_type', '').strip()
    fvalue = request.GET.get('filter_value', '').strip()
    if not ftype or not fvalue:
        return JsonResponse({'error': 'filter_type and filter_value required'}, status=400)

    qs = BatteryInterventionLog.objects.select_related(
        'reported_by', 'last_updated_by', 'acknowledged_by'
    ).prefetch_related('capa_actions', 'work_logs')

    if ftype == 'reporter':
        # fvalue = full name "First Last" or username
        parts = fvalue.split()
        if len(parts) >= 2:
            qs = qs.filter(
                Q(reported_by__first_name__iexact=parts[0]) &
                Q(reported_by__last_name__iexact=' '.join(parts[1:]))
            )
        else:
            qs = qs.filter(
                Q(reported_by__username__iexact=fvalue) |
                Q(reported_by__first_name__iexact=fvalue) |
                Q(reported_by__last_name__iexact=fvalue)
            )
    elif ftype == 'resolver':
        qs = qs.filter(resolved_by__iexact=fvalue)
    elif ftype == 'vehicle':
        qs = qs.filter(vehicle_number__iexact=fvalue)
    elif ftype == 'month':
        # fvalue = "Jun 2025"
        try:
            from datetime import datetime
            dt = datetime.strptime(fvalue, '%b %Y')
            qs = qs.filter(
                issue_reported_date__year=dt.year,
                issue_reported_date__month=dt.month,
            )
        except ValueError:
            return JsonResponse({'error': f'Invalid month format: {fvalue}'}, status=400)
    elif ftype == 'severity':
        # fvalue = chart label, e.g. "Critical" — matches the model value case-insensitively
        qs = qs.filter(severity__iexact=fvalue)
    elif ftype == 'status':
        # fvalue = chart label, e.g. "In Progress" — map back to the stored status code
        status_key_map = {
            'open': 'open',
            'acknowledged': 'acknowledged',
            'in progress': 'in_progress',
            'under review': 'under_review',
            'resolved': 'resolved',
            'closed': 'closed',
        }
        status_key = status_key_map.get(fvalue.strip().lower())
        if not status_key:
            return JsonResponse({'error': f'Invalid status: {fvalue}'}, status=400)
        qs = qs.filter(status=status_key)
    else:
        return JsonResponse({'error': f'Unknown filter_type: {ftype}'}, status=400)

    qs = qs.order_by('-issue_reported_date')
    logs = _serialize_logs(qs)
    return JsonResponse({'filter_type': ftype, 'filter_value': fvalue, 'count': len(logs), 'logs': logs})


def _serialize_logs(qs):
    """Convert a BatteryInterventionLog queryset to a list of dicts for JSON."""
    logs = []
    for log in qs:
        # CAPA summary
        capas = list(log.capa_actions.all())
        ex = export_columns.columns(log)
        capa_list = [
            {
                'action_type': ca.get_action_type_display(),
                'description': ca.action_description or '',
                'owner':       ca.owner or '',
                'due_date':    ca.due_date.strftime('%d %b %Y') if ca.due_date else '',
                'status':      ca.get_status_display(),
            }
            for ca in capas
        ]
        # RCA / Risk
        try:
            ra = log.risk_assessment
            rca_info = {
                'rpn_score':  ra.rpn_score,
                'hazard':     ra.hazard_type or '',
                'likelihood': ra.likelihood,
                'severity':   ra.severity,
                'detectability': ra.detectability,
                'reg_notif':  ra.regulatory_notification_required,
            }
        except Exception:
            rca_info = {}

        logs.append({
            'issue_id':            log.issue_id,
            'issue_reported_date': log.issue_reported_date.strftime('%d %b %Y') if log.issue_reported_date else '',
            'issue_resolved_date': log.issue_resolved_date.strftime('%d %b %Y') if log.issue_resolved_date else '',
            'vehicle_number':      log.vehicle_number or '',
            'depot':               log.depot or '',
            'project_depot':       log.project_depot or '',
            'vehicle_model':       log.vehicle_model or '',
            'severity':            log.get_severity_display(),
            'severity_key':        log.severity,
            'status':              log.get_status_display(),
            'status_key':          log.status,
            'alarm_type':          log.alarm_type or '',
            'alarm_type_label':    alarm_label(log.alarm_type),
            'issue':               log.issue or '',
            'cause':               log.cause or '',
            'solution':            log.solution or '',
            'preventive_measures': log.preventive_measures or '',
            'downtime_hours':      float(log.downtime_hours) if log.downtime_hours is not None else None,
            'rca_category':        log.get_rca_category_display() if log.rca_category else '',
            'rca_methodology':     log.rca_methodology or '',
            'reported_by':         log.reported_by.get_full_name() if log.reported_by else '',
            'resolved_by':         log.resolved_by or '',
            'resolver_type':       log.get_resolver_type_display() if log.resolver_type else '',
            'external_team':       (log.external_team_name or 'Yes') if log.external_team_involved else '',
            'acknowledged_by':     export_columns.person_name(log.acknowledged_by),
            'acknowledged_at':     export_columns.acknowledged_at_text(log),
            'hours_field_team':    ex[6],
            'hours_external_team': ex[7],
            'hours_total':         ex[8],
            'remarks':             log.remarks or '',
            'capa_actions':        capa_list,
            'rca_info':            rca_info,
        })
    return logs


# ---------------------------------------------------------------------------
# Downloads — background job + bell notification (all report downloads)
# ---------------------------------------------------------------------------

_EXPORT_FILTER_KEYS = ('status', 'severity', 'alarm_type', 'date_from', 'date_to', 'search', 'vehicle', 'project')


def _export_job_view(job):
    return {
        'job_id': job.id,
        'report_type': job.report_type,
        'status': job.status,
        'status_display': job.get_status_display(),
        'is_active': job.is_active,
        'ready': job.ready,
        'error': job.error,
        'row_count': job.row_count,
        'file_name': job.file_name,
        'download_url': f"{reverse('reports:report_export_download')}?job={job.id}" if job.ready else '',
        'created_at': timezone.localtime(job.created_at).isoformat(),
    }


@login_required
@require_POST
def report_export_start(request):
    """Queue a download (``report_type`` + the report's current filters) and return at once."""
    report_type = request.POST.get('report_type', '').strip()
    if report_type not in REPORT_TYPES or report_type in JOB_BUILT_TYPES:   # job-built types have their own start view
        return JsonResponse({'success': False, 'error': 'Unknown report type.'}, status=400)

    # Every download covers an explicit period -- never "all dates" by default.
    try:
        period_from = date.fromisoformat(request.POST.get('date_from', '').strip())
        period_to = date.fromisoformat(request.POST.get('date_to', '').strip())
    except ValueError:
        return JsonResponse({'success': False, 'error': 'Choose a start and end date for the report.'}, status=400)
    if period_from > period_to:
        return JsonResponse({'success': False, 'error': 'The start date must be on or before the end date.'}, status=400)

    filters = {k: request.POST.get(k, '').strip() for k in _EXPORT_FILTER_KEYS if request.POST.get(k, '').strip()}
    filters['date_from'] = period_from.isoformat()
    filters['date_to'] = period_to.isoformat()

    ReportExportJob.expire_stale(user=request.user)       # a job whose worker died must not block a new request
    # Same report for the same period already building: reuse it instead of starting a twin.
    active = ReportExportJob.objects.filter(
        user=request.user, report_type=report_type, filters=filters,
        status__in=[ReportExportJob.Status.PENDING, ReportExportJob.Status.RUNNING],
    ).first()
    if active:
        return JsonResponse({'success': True, 'already_running': True, 'job': _export_job_view(active)})

    job = ReportExportJob.objects.create(user=request.user, report_type=report_type, filters=filters)
    task_id = enqueue_report_export(job.id)
    if task_id:
        ReportExportJob.objects.filter(pk=job.pk).update(celery_task_id=task_id)
    job.refresh_from_db()
    return JsonResponse({'success': True, 'already_running': False, 'job': _export_job_view(job)})


@login_required
@require_GET
def report_export_status(request):
    """JSON snapshot of one job (``?job=<id>``) owned by the caller."""
    try:
        job = ReportExportJob.objects.exclude(report_type__in=JOB_BUILT_TYPES).get(pk=request.GET.get('job'), user=request.user)
    except (ReportExportJob.DoesNotExist, ValueError, TypeError):
        raise Http404('job not found')
    return JsonResponse({'success': True, 'job': _export_job_view(job)})


@login_required
@require_GET
def report_export_download(request):
    """Stream the finished file for one job (``?job=<id>``); owner only."""
    try:
        job = ReportExportJob.objects.exclude(report_type__in=JOB_BUILT_TYPES).get(pk=request.GET.get('job'), user=request.user)
    except (ReportExportJob.DoesNotExist, ValueError, TypeError):
        raise Http404('job not found')
    if not job.ready:
        raise Http404('file not ready yet')
    if not default_storage.exists(job.file_path):
        raise Http404('file is no longer available')

    spec = REPORT_TYPES.get(job.report_type, {})
    response = StreamingHttpResponse(
        default_storage.open(job.file_path, 'rb'),
        content_type=spec.get('content_type', 'application/octet-stream'),
    )
    response['Content-Disposition'] = f'attachment; filename="{job.file_name or f"report_{job.id}"}"'
    return response


# ---------------------------------------------------------------------------
# Admin-only: bulk status change
# ---------------------------------------------------------------------------

@login_required
@require_POST
def battery_intervention_bulk_status_update(request):
    """Change the status of many BatteryInterventionLog rows in one click.

    POST JSON body: {"issue_ids": ["A1B2C3", ...], "status": "closed"}
    """
    if not request.user.is_staff:
        return HttpResponseForbidden('Only admins can change status in bulk.')

    try:
        payload = json.loads(request.body or '{}')
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Invalid JSON body'}, status=400)

    issue_ids = payload.get('issue_ids') or []
    new_status = (payload.get('status') or '').strip()

    valid_statuses = dict(BatteryInterventionLog.STATUS_CHOICES)
    if new_status not in valid_statuses:
        return JsonResponse({'error': f'Invalid status: {new_status}'}, status=400)
    if not issue_ids:
        return JsonResponse({'error': 'No logs selected'}, status=400)

    logs = BatteryInterventionLog.objects.filter(issue_id__in=issue_ids)
    updated = 0
    skipped = []
    for log in logs:
        # Resolved / Closed needs the same details as the Resolve button: solution, resolver, downtime.
        # Setting the status alone would leave an issue "closed" with nothing recorded.
        if new_status in BatteryInterventionLog.RESOLUTION_STATUSES and log.status not in BatteryInterventionLog.RESOLUTION_STATUSES:
            missing = log.missing_resolution_details()
            if missing:
                skipped.append({'issue_id': log.issue_id, 'missing': missing})
                continue
        if log.status == new_status:
            continue
        log.status = new_status
        log.save(user=request.user)
        updated += 1

    return JsonResponse({'success': True, 'updated': updated, 'skipped': skipped, 'status': new_status})
