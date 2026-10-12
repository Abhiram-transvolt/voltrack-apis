import csv
import json
import io
from collections import defaultdict
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Avg, Case, Count, F, FloatField, IntegerField, Max, Min, Q, Sum, When
from django.db.models.functions import TruncMonth, TruncWeek
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from vehicle.models.capa_action import CAPAAction
from vehicle.models.risk_assesment import RiskAssessment
from vehicle.models.lesson_learned import LessonsLearned

__all__ = [
    'battery_intervention_report',
    'battery_intervention_report_download_csv',
    'battery_intervention_report_download_full_csv',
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

    if status_filter:
        # Supports a single value ("open") or comma-separated multiple
        # ("resolved,closed") — the latter powers the "Resolved / Closed"
        # KPI card, which represents two statuses at once.
        statuses = [s.strip() for s in status_filter.split(',') if s.strip()]
        qs = qs.filter(status__in=statuses)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if alarm_filter:
        qs = qs.filter(alarm_type__icontains=alarm_filter)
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
    # ── Download shortcut ──────────────────────────────────────────────
    dl = request.GET.get('download', '')
    if dl == 'csv':
        return battery_intervention_report_download_csv(request)
    if dl == 'full_csv':
        return battery_intervention_report_download_full_csv(request)

    spv = request.session.get('selected_project')


    # ── Base queryset — ALL projects (no depot/spv filter) ─────────────────
    base_qs = BatteryInterventionLog.objects.select_related(
        'reported_by', 'last_updated_by'
    ).prefetch_related('capa_actions', 'attachments')

    filtered_qs = _apply_filters(base_qs, request)

    # ── KPI Summary ────────────────────────────────────────────────────────
    total         = filtered_qs.count()
    open_count    = filtered_qs.filter(status='open').count()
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
        'labels': ['Open', 'In Progress', 'Under Review', 'Resolved', 'Closed'],
        'values': [
            status_map.get('open', 0),
            status_map.get('in_progress', 0),
            status_map.get('under_review', 0),
            status_map.get('resolved', 0),
            status_map.get('closed', 0),
        ],
        'colors': ['#ef4444', '#f59e0b', '#a78bfa', '#22c55e', '#9ca3af'],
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
    all_alarms = (
        base_qs
        .exclude(alarm_type__isnull=True).exclude(alarm_type='')
        .values_list('alarm_type', flat=True)
        .distinct().order_by('alarm_type')
    )

    # ── Pagination (25 rows per page) — sorted by date, then criticality ───
    table_qs = _order_by_date_then_severity(filtered_qs)
    page_obj, page_range, total_pages, query_string = _paginate_logs(table_qs, request)

    under_review = filtered_qs.filter(status='under_review').count()

    context = {
        'spv': spv,
        # KPIs
        'total': total,
        'open_count': open_count,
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
        'alarm_filter':    request.GET.get('alarm_type', ''),
        'date_from':       request.GET.get('date_from', ''),
        'date_to':         request.GET.get('date_to', ''),
        'search':          request.GET.get('search', ''),
        'vehicle_filter':  request.GET.get('vehicle', ''),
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

    qs = BatteryInterventionLog.objects.select_related('reported_by').filter(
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
        'reported_by', 'last_updated_by'
    ).prefetch_related('capa_actions')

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
            'issue':               log.issue or '',
            'cause':               log.cause or '',
            'solution':            log.solution or '',
            'preventive_measures': log.preventive_measures or '',
            'downtime_hours':      float(log.downtime_hours) if log.downtime_hours is not None else None,
            'rca_category':        log.get_rca_category_display() if log.rca_category else '',
            'rca_methodology':     log.rca_methodology or '',
            'reported_by':         log.reported_by.get_full_name() if log.reported_by else '',
            'resolved_by':         log.resolved_by or '',
            'remarks':             log.remarks or '',
            'capa_actions':        capa_list,
            'rca_info':            rca_info,
        })
    return logs


# ---------------------------------------------------------------------------
# CSV Download — summary (one row per log, key fields)
# ---------------------------------------------------------------------------

@login_required
def battery_intervention_report_download_csv(request):
    base_qs = BatteryInterventionLog.objects.select_related('reported_by', 'last_updated_by')
    qs = _apply_filters(base_qs, request).order_by('-issue_reported_date')

    response = HttpResponse(content_type='text/csv')
    fname = f"battery_intervention_report_{date.today().strftime('%Y%m%d')}.csv"
    response['Content-Disposition'] = f'attachment; filename="{fname}"'

    writer = csv.writer(response)
    writer.writerow([
        '#', 'Issue ID', 'Reported Date', 'Resolved Date',
        'Vehicle No.', 'Vehicle Model', 'Depot', 'Project Depot',
        'Alarm Type', 'Severity', 'Status',
        'Battery Pack / Serial', 'Asset Tag', 'Affected Qty', 'Fault Code',
        'RCA Category', 'RCA Methodology',
        'Issue Description', 'Cause', 'Solution', 'Preventive Measures',
        'Downtime (hrs)', 'Effectiveness',
        'Target Closure Date', 'Owner', 'Re-inspection Date',
        'Reported By', 'Resolved By', 'Last Updated By',
        'CAPA Count', 'CAPA Open', 'CAPA Overdue',
        'RPN Score', 'Regulatory Notification',
        'Avg Detect (hrs)', 'Avg Resolve (hrs)', 'Recurrence',
        'Remarks',
    ])

    for idx, log in enumerate(qs, 1):
        # CAPA
        capas = log.capa_actions.all()
        capa_count   = capas.count()
        capa_open    = capas.filter(status='open').count()
        capa_overdue = capas.filter(status='overdue').count()

        # Risk
        try:
            rpn = log.risk_assessment.rpn_score
            reg = 'Yes' if log.risk_assessment.regulatory_notification_required else 'No'
        except RiskAssessment.DoesNotExist:
            rpn, reg = '', ''

        # Lessons
        try:
            ll = log.lessons_learned
            detect  = ll.time_to_detect_hours or ''
            resolve = ll.time_to_resolve_hours or ''
            recur   = ll.recurrence_count
        except LessonsLearned.DoesNotExist:
            detect = resolve = recur = ''

        writer.writerow([
            idx,
            log.issue_id,
            log.issue_reported_date.strftime('%Y-%m-%d') if log.issue_reported_date else '',
            log.issue_resolved_date.strftime('%Y-%m-%d') if log.issue_resolved_date else '',
            log.vehicle_number,
            log.vehicle_model or '',
            log.depot,
            log.project_depot or '',
            log.alarm_type or '',
            log.get_severity_display(),
            log.get_status_display(),
            log.battery_pack_id_serial_number or '',
            log.asset_tag or '',
            log.affected_quantity if log.affected_quantity is not None else '',
            log.fault_code or '',
            log.get_rca_category_display() if log.rca_category else '',
            log.rca_methodology or '',
            log.issue or '',
            log.cause or '',
            log.solution or '',
            log.preventive_measures or '',
            log.downtime_hours if log.downtime_hours is not None else '',
            log.get_effectiveness_check_display(),
            log.target_closure_date.strftime('%Y-%m-%d') if log.target_closure_date else '',
            log.owner or '',
            log.reinspection_date.strftime('%Y-%m-%d') if log.reinspection_date else '',
            log.reported_by.get_full_name() if log.reported_by else '',
            log.resolved_by or '',
            log.last_updated_by.get_full_name() if log.last_updated_by else '',
            capa_count,
            capa_open,
            capa_overdue,
            rpn,
            reg,
            detect,
            resolve,
            recur,
            log.remarks or '',
        ])

    return response


# ---------------------------------------------------------------------------
# Excel Download — full detail, one sheet per section
# ---------------------------------------------------------------------------

_XLSX_HEADER_FILL = PatternFill(start_color='1D4ED8', end_color='1D4ED8', fill_type='solid')
_XLSX_HEADER_FONT = Font(color='FFFFFF', bold=True)


def _write_xlsx_sheet(wb, title, headers, rows):
    """Add a sheet to the workbook with a styled header row, the given data
    rows, sane column widths, and a frozen header — shared by every section
    of the full-detail export so they render consistently.
    """
    ws = wb.create_sheet(title=title[:31])  # Excel sheet-name limit
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = _XLSX_HEADER_FONT
        cell.fill = _XLSX_HEADER_FILL
        cell.alignment = Alignment(vertical='center')
    ws.freeze_panes = 'A2'

    for row in rows:
        ws.append(row)

    widths = [len(str(h)) for h in headers]
    for row in rows:
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(str(val)) if val is not None else 0)
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 60)

    return ws


@login_required
def battery_intervention_report_download_full_csv(request):
    base_qs = BatteryInterventionLog.objects.select_related('reported_by').prefetch_related('capa_actions')
    qs = _apply_filters(base_qs, request).order_by('-issue_reported_date')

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
            log.alarm_type or '',
            log.issue or '',
            log.cause or '',
            log.solution or '',
            log.downtime_hours or '',
            log.reported_by.get_full_name() if log.reported_by else '',
            log.resolved_by or '',
            rpn,
            log.remarks or '',
        ])
    _write_xlsx_sheet(wb, 'Intervention Logs', [
        'Issue ID', 'Reported Date', 'Vehicle', 'Depot', 'Severity', 'Status',
        'Alarm Type', 'Issue', 'Cause', 'Solution', 'Downtime (hrs)',
        'Reported By', 'Resolved By', 'RPN Score', 'Remarks',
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
            capa.get_verification_30_day_display(),
            capa.get_verification_60_day_display(),
            capa.get_verification_90_day_display(),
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
    buffer.seek(0)

    fname = f"battery_intervention_full_{date.today().strftime('%Y%m%d')}.xlsx"
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{fname}"'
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
    for log in logs:
        log.status = new_status
        log.save(user=request.user)
        updated += 1

    return JsonResponse({'success': True, 'updated': updated, 'status': new_status})
