import json
import logging
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, DateField, F, IntegerField, Max, Q, Value, When
from django.db.models.functions import Length, Lower, Trim
from django.http import JsonResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
import csv

from dashboard.export_safety import safe_text

from email_service.services.emailservice import cns_email_service
from vehicle.forms import (
    BatteryInterventionLogForm,
    FirstNoticeForm,
    RCAUpdateForm,
    InterventionOperationalForm,
    RiskAssessmentForm,
    CAPAActionForm,
    LessonsLearnedForm,
    _get_resolver_choices,
    depot_choices_for,
    model_type_choices,
)
from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionLog, BatteryInterventionAttachment, InterventionWorkLog, work_hours_totals,
)
from vehicle.models.risk_assesment import RiskAssessment
from vehicle.service import intervention_export as export_columns
from vehicle.service.intervention_teams import clean_team, parse_hours, truthy
from vehicle.models.capa_action import CAPAAction
from vehicle.models.lesson_learned import LessonsLearned
from vehicle.service.intervention_rules import (
    HISTORY_MONTHS,
    RECURRENCE_MONTHS,
    alarm_group,
    alarm_filter_options,
    alarm_filter_q,
    alarm_key,
    alarm_label,
    normalise_alarm,
    fix_date,
    flag_failed_fixes,
    history_start,
    normalise_vehicle,
    recent_fixes,
    recurrence_count,
    RISK_DEFAULTS_BY_ALARM,
    recurrence_start,
    vehicle_logs,
    with_alarm_key,
)

logger = logging.getLogger(__name__)

# Table-header sorting (sort key -> model field), done in the database so it covers every page.
SORTABLE_COLUMNS = {
    'issue_id': 'issue_id',
    'reported_date': 'issue_reported_date',
    'vehicle': 'vehicle_number',
    'depot': 'depot',
    'project_depot': 'project_depot',
    'alarm_type': 'alarm_type',
    'issue': 'issue',
    'severity': 'severity',
    'status': 'status',
    # shown as a person's name, so sort by name (a tuple = several fields, in order)
    'reported_by': ('reported_by__first_name', 'reported_by__last_name', 'reported_by__username'),
}
# Severity and status sort by meaning, not alphabetically.
SEVERITY_ORDER = ['low', 'medium', 'high', 'critical']
STATUS_ORDER = ['open', 'acknowledged', 'in_progress', 'under_review', 'resolved', 'closed']


def _rank_case(field, order):
    return Case(
        *[When(**{field: value}, then=Value(i)) for i, value in enumerate(order)],
        default=Value(len(order)), output_field=IntegerField(),
    )


__all__ = [
    'battery_intervention_logs',
    'battery_intervention_log_create',
    'battery_intervention_log_update',
    'battery_intervention_log_delete',
    'battery_intervention_log_attachments',
    'battery_intervention_logs_download_csv',
    'battery_intervention_log_details_api',
    'battery_intervention_suggestions',
    'battery_intervention_resolve',
    'battery_intervention_acknowledge',
    'battery_intervention_external_team',
    'battery_intervention_work_log_add',
    'battery_intervention_work_log_delete',
    'battery_intervention_field_suggestions',
    'battery_intervention_first_notice_create',
    'battery_intervention_first_notice_update',
    'battery_intervention_rca_update',
    'battery_intervention_intervention_update',
    'battery_intervention_risk_assessment_save',
    'battery_intervention_capa_save',
    'battery_intervention_capa_delete',
    'battery_intervention_lessons_save',
    'battery_intervention_wizard_data',
    'battery_intervention_add_resolver',
]


def _overdue_q():
    """Past its target closure date and not yet resolved. The page and its CSV both use this one rule."""
    return (Q(target_closure_date__lt=timezone.localdate())
            & ~Q(status__in=BatteryInterventionLog.RESOLUTION_STATUSES))


@login_required
def battery_intervention_wizard_data(request, log_id):
    try:
        log = get_object_or_404(BatteryInterventionLog, pk=log_id)
        try:
            risk = log.risk_assessment
        except RiskAssessment.DoesNotExist:
            risk = None

        try:
            lessons = log.lessons_learned
        except LessonsLearned.DoesNotExist:
            lessons = None

        capa = log.capa_actions.order_by('-created_at').first()

        return JsonResponse({
            'success': True,
            'log': {
                'id': log.id,
                'issue_id': log.issue_id,
                'issue_reported_date': log.issue_reported_date.isoformat() if log.issue_reported_date else '',
                'issue_resolved_date': log.issue_resolved_date.isoformat() if log.issue_resolved_date else '',
                'vehicle_number': log.vehicle_number,
                'alarm_type': normalise_alarm(log.alarm_type),   # the stored value, so the edit form can select it
                'alarm_type_label': log.alarm_display,
                'ticket_type': log.ticket_type,
                'pm_category': log.pm_category,
                'severity': log.severity,
                'status': log.status,
                'project_depot': log.project_depot or '',
                'vehicle_model': log.vehicle_model or '',
                'issue': log.issue or '',
                'cause': log.cause or '',
                'rca_methodology': log.rca_methodology or '',
                'rca_category': log.rca_category or '',
                'solution': log.solution or '',
                'preventive_measures': log.preventive_measures or '',
                'observation': log.observation or '',
                'remarks': log.remarks or '',
                'downtime_hours': log.downtime_hours if log.downtime_hours is not None else '',
                'resolved_by': log.resolved_by or '',
                'external_team_involved': log.external_team_involved,
                'external_team_name': log.external_team_name or '',
                'resolver_type': log.resolver_type or '',
                'effectiveness_check': log.effectiveness_check or '',
                'effectiveness_review_date': log.effectiveness_review_date.isoformat() if log.effectiveness_review_date else '',
                'review_date_30': log.review_date_30.isoformat() if log.review_date_30 else '',
                'review_date_60': log.review_date_60.isoformat() if log.review_date_60 else '',
                'target_closure_date': log.target_closure_date.isoformat() if log.target_closure_date else '',
                'owner': log.owner or '',
                'reinspection_date': log.reinspection_date.isoformat() if log.reinspection_date else '',
                'battery_pack_id_serial_number': log.battery_pack_id_serial_number or '',
                'asset_tag': log.asset_tag or '',
                'affected_quantity': log.affected_quantity if log.affected_quantity is not None else '',
                'fault_code': log.fault_code or '',
            },
            'risk': {
                'hazard_type': risk.hazard_type if risk else '',
                'hazard_scope': risk.hazard_scope if risk else '',
                'likelihood': risk.likelihood if risk else '',
                'severity': risk.severity if risk else '',
                'detectability': risk.detectability if risk else '',
                'current_controls': risk.current_controls if risk else '',
                'detection_gap': risk.detection_gap if risk else '',
                'regulatory_notification_required': risk.regulatory_notification_required if risk else False,
                'insurance_notification_required': risk.insurance_notification_required if risk else False,
            },
            'capa': _capa_payload(capa),
            'capa_actions': _capa_list_payload(log),
            'lessons': {
                'summary': lessons.summary if lessons else '',
                'what_worked_well': lessons.what_worked_well if lessons else '',
                'what_failed': lessons.what_failed if lessons else '',
                'key_insight': lessons.key_insight if lessons else '',
                'recommendations': lessons.recommendations if lessons else '',
                'failure_mode_tag': lessons.failure_mode_tag if lessons else '',
                'resolution_approach_tag': lessons.resolution_approach_tag if lessons else '',
                'time_to_detect_hours': lessons.time_to_detect_hours if lessons else '',
                'time_to_resolve_hours': lessons.time_to_resolve_hours if lessons else '',
                'recurrence_count': lessons.recurrence_count if lessons else '',
            }
        })
    except Exception:
        logger.exception("battery_intervention_log_details failed")
        return JsonResponse(
            {'success': False, 'error': "We couldn't load this log right now. Please try again."},
            status=500)


def _render_log_row(request, log):
    """The logs-table row for one ticket, so a new ticket can be added without reloading the page."""
    log.attachment_count = log.attachments.count()
    return render_to_string('vehicle/partials/_log_row.html', {'log': log, 'row_number': '\u2022'}, request=request)


def _auto_dates_payload(log):
    """The resolved date and review dates as saved, so the wizard can show what was auto-filled."""
    def iso(d):
        return d.isoformat() if d else ''
    return {
        'issue_resolved_date': iso(log.issue_resolved_date),
        'target_closure_date': iso(log.target_closure_date),
        'effectiveness_review_date': iso(log.effectiveness_review_date),
        'review_date_30': iso(log.review_date_30),
        'review_date_60': iso(log.review_date_60),
    }


# -- Repeat check + "similar past issue" suggestions ---------------------------------

SIMILAR_LIMIT = 5


def _brief(log, group=None):
    return {
        'same_alarm': bool(group) and alarm_key(log.alarm_type) in group,
        'id': log.id,
        'issue_id': log.issue_id,
        'alarm_type': log.alarm_type or '',
        'alarm_type_label': log.alarm_display,
        'status': log.status,
        'status_display': log.get_status_display(),
        'severity': log.severity,
        'severity_display': log.get_severity_display(),
        'reported_date': log.issue_reported_date.isoformat() if log.issue_reported_date else '',
    }


def _vehicle_history(log):
    """
    This vehicle's tickets over the last 3 months (up to this ticket's reported date), with a one-line
    summary, so a ticket is never read in isolation.
    """
    ref = log.issue_reported_date
    tickets = list(
        vehicle_logs(log.vehicle_number)
        .filter(issue_reported_date__gte=history_start(ref), issue_reported_date__lte=ref)
        .order_by('-issue_reported_date', '-id')
    )
    recent_cutoff = recurrence_start(ref)
    resolution = BatteryInterventionLog.RESOLUTION_STATUSES
    total = len(tickets)
    recent = sum(1 for t in tickets if t.issue_reported_date >= recent_cutoff)
    critical = sum(1 for t in tickets if t.severity == 'critical')
    resolved = sum(1 for t in tickets if t.status in resolution)
    still_open = total - resolved

    plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"
    # For a recent ticket the window reads "the last 3 months"; for an older one, "the 3 months up to <date>".
    if ref >= timezone.localdate() - timedelta(days=31):
        span, recent_span = f"the last {HISTORY_MONTHS} months", "the last month"
    else:
        span, recent_span = f"the {HISTORY_MONTHS} months up to {ref:%d %b %Y}", "the month before"
    if total <= 1:
        summary = f"No other tickets for this vehicle in {span}."
    else:
        summary = (
            f"This vehicle has {plural(total, 'ticket')} in {span} "
            f"({recent} in {recent_span}): {critical} critical, {resolved} resolved, {still_open} open."
        )
    return {
        'window_months': HISTORY_MONTHS,
        'total': total,
        'recent_total': recent,
        'critical': critical,
        'resolved': resolved,
        'open': still_open,
        'summary': summary,
        'tickets': [{**_brief(t), 'is_current': t.pk == log.pk} for t in tickets[:12]],
    }


# Fields whose wording people reuse, and where each one lives.
SUGGESTION_LOG_FIELDS = ('cause', 'solution', 'preventive_measures', 'observation')
SUGGESTION_RISK_FIELDS = ('current_controls', 'detection_gap')
SUGGESTION_MIN_LENGTH, SUGGESTION_MAX_LENGTH = 8, 400
SUGGESTION_MIN_USES, SUGGESTION_LIMIT = 2, 5


def _common_values(queryset, field, alarm_field, depot_field, group, project):
    """The wording used most often for ``field`` on tickets of the same alarm in this project."""
    qs = with_alarm_key(queryset, alarm_field)
    if group:
        qs = qs.filter(_alarm_key__in=group)
    if project:
        qs = qs.filter(**{f'{depot_field}__iexact': project})
    rows = (
        qs.exclude(**{f'{field}__isnull': True})
        .annotate(_norm=Lower(Trim(field)), _len=Length(field))
        .filter(_len__gte=SUGGESTION_MIN_LENGTH, _len__lte=SUGGESTION_MAX_LENGTH)
        .values('_norm')
        .annotate(n=Count('id'), text=Max(field))
        .filter(n__gte=SUGGESTION_MIN_USES)       # one-off wording is not a suggestion
        .order_by('-n', '-text')[:SUGGESTION_LIMIT]
    )
    return [{'text': (row['text'] or '').strip(), 'count': row['n']} for row in rows]


@login_required
@require_GET
def battery_intervention_field_suggestions(request):
    """
    Wording other people in this project reused for the same alarm (cause, solution, preventive
    measures, observation, current controls, detection gap), and owner choices: recent owners in the
    project, the resolver list, and the current user. Query: ``fields`` (comma separated), ``alarm_type``.
    """
    requested = [f.strip() for f in (request.GET.get('fields') or '').split(',')]
    fields = [f for f in dict.fromkeys(requested) if f in SUGGESTION_LOG_FIELDS + SUGGESTION_RISK_FIELDS + ('owner',)][:8]
    group = alarm_group((request.GET.get('alarm_type') or '').strip())
    project = request.session.get('selected_project')

    suggestions = {}
    for field in fields:
        if field in SUGGESTION_LOG_FIELDS:
            suggestions[field] = _common_values(
                BatteryInterventionLog.objects, field, 'alarm_type', 'depot', group, project)
        elif field in SUGGESTION_RISK_FIELDS:
            suggestions[field] = _common_values(
                RiskAssessment.objects, field, 'intervention__alarm_type', 'intervention__depot', group, project)

    payload = {'success': True, 'suggestions': suggestions}
    if 'owner' in fields:
        logs = BatteryInterventionLog.objects.exclude(owner__isnull=True).exclude(owner='')
        if project:
            logs = logs.filter(depot__iexact=project)
        recent = [r['owner'] for r in logs.values('owner').annotate(last=Max('updated_at')).order_by('-last')[:8]]
        resolvers = [value for value, _label in _get_resolver_choices(project_name=project) if value and value != '__other__']
        me = request.user.get_full_name().strip() or request.user.username
        ordered, seen = [], set()
        for name in recent + resolvers + [me]:
            key = (name or '').strip().lower()
            if key and key not in seen:
                seen.add(key)
                ordered.append(name.strip())
        payload['owners'] = {'recent': recent, 'resolvers': resolvers, 'me': me, 'options': ordered}
    return JsonResponse(payload)


def _parse_date(value, default):
    try:
        return date.fromisoformat((value or '').strip())
    except ValueError:
        return default


@login_required
@require_GET
def battery_intervention_suggestions(request):
    """
    Help while filling the form:
      * ``repeat``  - the vehicle's earlier logs from the last 3 months (same alarm, and anything
                      still open), so a repeat or a duplicate is flagged before it is saved. It also
                      carries the recurrence count: earlier occurrences of the same alarm within
                      the last month;
      * ``similar`` - resolved logs from the current project with the same alarm, whose cause /
                      solution can be reused (other projects' logs are never suggested).
    Query: ``vehicle``, ``alarm_type``, optional ``date`` (reported date), ``exclude`` (log id)
    and ``vehicle_model``.
    """
    vehicle = (request.GET.get('vehicle') or '').strip()
    alarm = (request.GET.get('alarm_type') or '').strip()
    if not vehicle:
        return JsonResponse({'success': True, 'repeat': None, 'similar': []})

    ref_date = _parse_date(request.GET.get('date'), timezone.localdate())
    exclude_id = request.GET.get('exclude')
    start_history = history_start(ref_date)
    start_recurrence = recurrence_start(ref_date)

    own = vehicle_logs(vehicle)
    if exclude_id and exclude_id.isdigit():
        own = own.exclude(pk=int(exclude_id))
    group = alarm_group(alarm)
    own = with_alarm_key(own)

    # --- repeat check -------------------------------------------------------------
    same_alarm = own.filter(_alarm_key__in=group) if group else own.none()
    recent_same = list(
        same_alarm.filter(issue_reported_date__gte=start_history, issue_reported_date__lte=ref_date)
        .order_by('-issue_reported_date', '-id')
    )
    count_recurrence = sum(1 for log in recent_same if log.issue_reported_date >= start_recurrence)

    open_issues = list(
        own.filter(issue_reported_date__gte=start_history)
        .exclude(status__in=BatteryInterventionLog.RESOLUTION_STATUSES)
        .order_by('-issue_reported_date', '-id')[:5]
    )
    other_alarms_recent = (
        own.exclude(_alarm_key__in=group)
        .filter(issue_reported_date__gte=start_recurrence, issue_reported_date__lte=ref_date)
        .count()
    ) if group else 0

    failed_fixes = []
    for fix in recent_fixes(vehicle, alarm, ref_date, exclude_pk=int(exclude_id) if (exclude_id or '').isdigit() else None):
        failed_fixes.append({
            **_brief(fix, group),
            'resolved_date': fix_date(fix).isoformat() if fix_date(fix) else '',
            'days_since': (ref_date - fix_date(fix)).days if fix_date(fix) else None,
        })

    repeat = {
        'vehicle': vehicle,
        'alarm_type': alarm,
        'alarm_type_label': alarm_label(alarm),
        'history_months': HISTORY_MONTHS,
        'recurrence_months': RECURRENCE_MONTHS,
        'count_recurrence': count_recurrence,
        'count_history': len(recent_same),
        'recurrence_count': count_recurrence,
        'last': _brief(recent_same[0], group) if recent_same else None,
        'recent': [_brief(log, group) for log in recent_same[:5]],
        'open_issues': [_brief(log, group) for log in open_issues],
        'other_alarms_recent': other_alarms_recent,
        'failed_fixes': failed_fixes,
    }

    # --- similar past issues ------------------------------------------------------
    similar = []
    if group:
        spv = request.session.get('selected_project')
        pool = with_alarm_key(BatteryInterventionLog.objects).filter(
            _alarm_key__in=group,
            status__in=BatteryInterventionLog.RESOLUTION_STATUSES,
        ).exclude(cause='', solution='')
        if spv:
            pool = pool.filter(depot__iexact=spv)  # only this project's own history
        candidates = list(pool.order_by('-issue_reported_date', '-id')[:80])
        if exclude_id and exclude_id.isdigit():
            candidates = [c for c in candidates if c.pk != int(exclude_id)]
        wanted_vn = normalise_vehicle(vehicle)
        model = (request.GET.get('vehicle_model') or '').strip().lower()

        def score(log):
            return (
                4 * (normalise_vehicle(log.vehicle_number) == wanted_vn)
                + 2 * (bool(model) and (log.vehicle_model or '').strip().lower() == model)
            )

        seen = set()
        for log in sorted(candidates, key=lambda c: (score(c), c.issue_reported_date, c.id), reverse=True):
            key = ((log.cause or '').strip().lower(), (log.solution or '').strip().lower())
            if key in seen:
                continue  # the same write-up repeated across logs adds nothing
            seen.add(key)
            similar.append({
                **_brief(log, group),
                'vehicle_number': log.vehicle_number,
                'project': log.depot or '',
                'depot': log.project_depot or '',
                'issue': log.issue_summary[:240],
                'cause': log.cause or '',
                'solution': log.solution or '',
                'preventive_measures': log.preventive_measures or '',
                'rca_methodology': log.rca_methodology or '',
                'rca_category': log.rca_category or '',
                'same_vehicle': normalise_vehicle(log.vehicle_number) == wanted_vn,
            })
            if len(similar) >= SIMILAR_LIMIT:
                break

    return JsonResponse({'success': True, 'repeat': repeat, 'similar': similar})


MAX_RESOLVE_HOUR_ROWS = 20


def _resolve_hour_entries(request, involved):
    """Read the man-hour rows posted by the resolve dialog. Returns (entries, error messages)."""
    teams = request.POST.getlist('wl_team')
    persons = request.POST.getlist('wl_person')
    hours = request.POST.getlist('wl_hours')
    total = max(len(teams), len(persons), len(hours))
    if total > MAX_RESOLVE_HOUR_ROWS:
        return [], [f'Add at most {MAX_RESOLVE_HOUR_ROWS} man-hour entries at a time.']

    entries, problems = [], []
    for i in range(total):
        team = (teams[i] if i < len(teams) else '').strip() or InterventionWorkLog.TEAM_FIELD
        person = (persons[i] if i < len(persons) else '').strip()
        raw_hours = (hours[i] if i < len(hours) else '').strip()
        if not person and not raw_hours:
            continue                                     # an untouched row
        label = f'Entry {i + 1}'
        if team not in dict(InterventionWorkLog.TEAM_CHOICES):
            problems.append(f'{label}: choose Field Team or External Team.')
            continue
        if team == InterventionWorkLog.TEAM_EXTERNAL and not involved:
            problems.append(f'{label}: tick "external team" to record their hours.')
            continue
        if len(person) > 150:
            problems.append(f'{label}: keep the name under 150 characters.')
            continue
        value, err = parse_hours(raw_hours)
        if err:
            problems.append(f'{label}: {err}')
            continue
        entries.append({'team': team, 'person': person, 'hours': value})
    return entries, problems


@login_required
@require_POST
def battery_intervention_resolve(request, log_id):
    """
    Resolve (or close) an issue in one step. The details that make it resolved -- solution,
    who resolved it and the downtime -- are required, so an issue cannot be marked resolved empty.
    """
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    errors = {}

    status = (request.POST.get('status') or 'resolved').strip()
    if status not in BatteryInterventionLog.RESOLUTION_STATUSES:
        errors['status'] = ['Choose Resolved or Closed.']

    solution = (request.POST.get('solution') or '').strip()
    if not solution:
        errors['solution'] = ['Solution is required.']

    resolved_by = (request.POST.get('resolved_by') or '').strip()
    if not resolved_by or resolved_by == '__other__':
        errors['resolved_by'] = ['Resolved By is required.']

    # The dialog sends ``team_section`` along with the external-team fields. Without it (older callers)
    # the ticket's own external-team state is kept.
    if request.POST.get('team_section'):
        involved = truthy(request.POST.get('external_team_involved'))
        team_name = request.POST.get('external_team_name')
    else:
        involved, team_name = log.external_team_involved, log.external_team_name
    resolver_type = (request.POST.get('resolver_type') or BatteryInterventionLog.RESOLVER_FIELD_TEAM).strip()
    team_name, team_errors = clean_team(log, involved, team_name, resolver_type)
    errors.update(team_errors)

    # Man-hours are optional: any number of entries for the field team and the external team, each with
    # the person's name and the hours, dated the day it was resolved. Fully empty rows are ignored.
    entries, hour_errors = _resolve_hour_entries(request, involved)
    if hour_errors:
        errors['man_hours'] = hour_errors

    downtime = None
    try:
        downtime = float((request.POST.get('downtime_hours') or '').strip())
        if downtime < 0:
            raise ValueError
    except ValueError:
        errors['downtime_hours'] = ['Enter the downtime in hours (0 or more).']

    resolved_date = None
    raw_date = (request.POST.get('issue_resolved_date') or '').strip()
    if raw_date:
        resolved_date = _parse_date(raw_date, None)
        if resolved_date is None:
            errors['issue_resolved_date'] = ['Enter a valid date.']
        elif log.issue_reported_date and resolved_date < log.issue_reported_date:
            errors['issue_resolved_date'] = ['The resolved date cannot be before the reported date.']

    if errors:
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    log.solution = solution
    log.resolved_by = resolved_by
    log.resolver_type = resolver_type
    log.external_team_involved = involved
    log.external_team_name = team_name
    log.downtime_hours = downtime
    if resolved_date:
        log.issue_resolved_date = resolved_date
    log.status = status
    with transaction.atomic():
        log.save(user=request.user)
        work_date = min(resolved_date or timezone.localdate(), timezone.localdate())
        if log.issue_reported_date and work_date < log.issue_reported_date:
            work_date = log.issue_reported_date
        InterventionWorkLog.objects.bulk_create([
            InterventionWorkLog(log=log, team=e['team'], hours=e['hours'], person=e['person'],
                                work_date=work_date, note='Recorded when resolved', created_by=request.user)
            for e in entries
        ])

    return JsonResponse({
        'success': True,
        'message': f"Issue {log.issue_id} marked {log.get_status_display().lower()}.",
        'log': {
            'status': log.status,
            'status_display': log.get_status_display(),
            'solution': log.solution,
            'resolved_by': log.resolved_by,
            'resolver_type': log.resolver_type,
            'resolver_type_display': log.get_resolver_type_display(),
            **_work_log_payload(log),
            'downtime_hours': log.downtime_hours,
            'issue_resolved_date': log.issue_resolved_date.isoformat() if log.issue_resolved_date else '',
        },
        'auto_dates': {
            **_auto_dates_payload(log),
            'review_date_30': log.review_date_30.isoformat() if log.review_date_30 else '',
            'review_date_60': log.review_date_60.isoformat() if log.review_date_60 else '',
        },
    })


def _current_user_display(user):
    return user.get_full_name() or user.get_username()


def _duration_label(delta):
    """'3 h 20 min', '2 d 4 h', 'under a minute'."""
    minutes = int(delta.total_seconds() // 60)
    if minutes < 1:
        return 'under a minute'
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} d {hours} h" if hours else f"{days} d"
    if hours:
        return f"{hours} h {mins} min" if mins else f"{hours} h"
    return f"{mins} min"


def _capa_payload(capa):
    """One CAPA action as the wizard needs it (blank values when there is none)."""
    return {
        'id': capa.id if capa else '',
        'action_type': capa.action_type if capa else '',
        'action_type_display': capa.get_action_type_display() if capa else '',
        'action_description': capa.action_description if capa else '',
        'owner': capa.owner if capa else '',
        'due_date': capa.due_date.isoformat() if capa and capa.due_date else '',
        'completion_date': capa.completion_date.isoformat() if capa and capa.completion_date else '',
        'status': capa.status if capa else '',
        'status_display': capa.get_status_display() if capa else '',
        'verification_30_day': capa.verification_30_day if capa else '',
        'verification_60_day': capa.verification_60_day if capa else '',
        'verification_90_day': capa.verification_90_day if capa else '',
        'verification_notes': capa.verification_notes if capa else '',
        'requires_change_control': capa.requires_change_control if capa else False,
        'needs_effectiveness_checks': capa.needs_effectiveness_checks if capa else True,
    }


def _capa_list_payload(log):
    """Every CAPA action on the ticket, oldest first."""
    return [_capa_payload(c) for c in log.capa_actions.order_by('created_at', 'id')]


def _hours(value):
    """Decimal hours as a plain number for JSON (2 places, no float noise)."""
    return float(round(value, 2))


def _work_log_payload(log):
    """External-team details, the man-hour entries (oldest first) and the totals per team."""
    rows = list(log.work_logs.select_related('created_by').all())
    totals = work_hours_totals(log)
    return {
        'external_team_involved': log.external_team_involved,
        'external_team_name': log.external_team_name or '',
        'resolver_type': log.resolver_type,
        'resolver_type_display': log.get_resolver_type_display() if log.resolver_type else '',
        'work_logs': [{
            'id': r.id,
            'team': r.team,
            'team_display': r.get_team_display(),
            'hours': _hours(r.hours),
            'work_date': r.work_date.strftime('%d %b %Y'),
            'work_date_iso': r.work_date.isoformat(),
            'person': r.person,
            'note': r.note,
            'added_by': _current_user_display(r.created_by) if r.created_by else '',
        } for r in rows],
        'hours_field_team': _hours(totals[InterventionWorkLog.TEAM_FIELD]),
        'hours_external_team': _hours(totals[InterventionWorkLog.TEAM_EXTERNAL]),
        'hours_total': _hours(totals['total']),
    }


def _acknowledgement_payload(log):
    return {
        'acknowledged_by': _current_user_display(log.acknowledged_by) if log.acknowledged_by else '',
        'acknowledged_at': (
            timezone.localtime(log.acknowledged_at).strftime('%d %b %Y, %I:%M %p') if log.acknowledged_at else ''),
        'acknowledgement_note': log.acknowledgement_note or '',
    }


@login_required
@require_POST
def battery_intervention_acknowledge(request, log_id):
    """The field team confirms they have seen the ticket (Open -> Acknowledged).

    Who and when are recorded on the ticket and in the status history. An optional note can say, for
    example, when someone will visit. A ticket can be acknowledged once, and only while it is Open.
    """
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)

    if log.acknowledged_at:
        info = _acknowledgement_payload(log)
        who = info['acknowledged_by'] or 'someone'
        return JsonResponse({
            'success': False,
            'errors': {'__all__': [f"Already acknowledged by {who} on {info['acknowledged_at']}."]},
            'log': {'status': log.status, 'status_display': log.get_status_display(), **info},
        }, status=409)

    if log.status != 'open':
        return JsonResponse({
            'success': False,
            'errors': {'__all__': [f"Only an Open ticket can be acknowledged. This one is {log.get_status_display()}."]},
        }, status=400)

    note = (request.POST.get('note') or '').strip()
    if len(note) > 500:
        return JsonResponse({'success': False, 'errors': {'note': ['Keep the note under 500 characters.']}}, status=400)

    log.status = 'acknowledged'
    log.acknowledgement_note = note
    log.save(user=request.user)

    return JsonResponse({
        'success': True,
        'message': f"Issue {log.issue_id} acknowledged.",
        'log': {
            'status': log.status,
            'status_display': log.get_status_display(),
            **_acknowledgement_payload(log),
        },
    })


@login_required
@require_POST
def battery_intervention_external_team(request, log_id):
    """Say whether an external team is working on this ticket, and which one.

    Turning it off is refused while external man-hours are recorded, so no hours are left behind.
    """
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    involved = truthy(request.POST.get('involved'))
    name, errors = clean_team(log, involved, request.POST.get('name'), '')
    if errors:
        # Keep the popup's field names ("name") and its general-message slot.
        shaped = {'name': errors.get('external_team_name', [])} if 'external_team_name' in errors else {}
        if 'external_team_involved' in errors:
            shaped['__all__'] = errors['external_team_involved']
        return JsonResponse({'success': False, 'errors': shaped}, status=400)

    log.external_team_involved = involved
    log.external_team_name = name
    if not involved and log.resolver_type == BatteryInterventionLog.RESOLVER_EXTERNAL_TEAM:
        log.resolver_type = BatteryInterventionLog.RESOLVER_FIELD_TEAM
    log.save(user=request.user)
    return JsonResponse({'success': True, 'log': _work_log_payload(log)})


def _clean_work_log(request, log):
    """Validate one man-hours entry from POST. Returns (values, errors)."""
    errors, values = {}, {}

    team = (request.POST.get('team') or '').strip()
    if team not in dict(InterventionWorkLog.TEAM_CHOICES):
        errors['team'] = ['Choose Field Team or External Team.']
    elif team == InterventionWorkLog.TEAM_EXTERNAL and not log.external_team_involved:
        errors['team'] = ['No external team is on this ticket. Add the external team first.']
    values['team'] = team

    hours, err = parse_hours(request.POST.get('hours'))
    if err:
        errors['hours'] = [err]
    else:
        values['hours'] = hours

    raw_date = (request.POST.get('work_date') or '').strip()
    work_date = _parse_date(raw_date, None) if raw_date else timezone.localdate()
    if work_date is None:
        errors['work_date'] = ['Enter a valid date.']
    elif work_date > timezone.localdate():
        errors['work_date'] = ['The work date cannot be in the future.']
    elif log.issue_reported_date and work_date < log.issue_reported_date:
        errors['work_date'] = ['The work date cannot be before the reported date.']
    values['work_date'] = work_date

    person = (request.POST.get('person') or '').strip()
    note = (request.POST.get('note') or '').strip()
    if len(person) > 150:
        errors['person'] = ['Keep the name under 150 characters.']
    if len(note) > 300:
        errors['note'] = ['Keep the note under 300 characters.']
    values['person'], values['note'] = person, note
    return values, errors


@login_required
@require_POST
def battery_intervention_work_log_add(request, log_id):
    """Record one entry of man-hours for the field team or the external team."""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    values, errors = _clean_work_log(request, log)
    if errors:
        return JsonResponse({'success': False, 'errors': errors}, status=400)
    InterventionWorkLog.objects.create(log=log, created_by=request.user, **values)
    return JsonResponse({'success': True, 'message': 'Hours recorded.', 'log': _work_log_payload(log)})


@login_required
@require_POST
def battery_intervention_work_log_delete(request, log_id, work_log_id):
    """Remove a man-hours entry that was added by mistake."""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    entry = get_object_or_404(InterventionWorkLog, pk=work_log_id, log=log)
    entry.delete()
    return JsonResponse({'success': True, 'message': 'Entry removed.', 'log': _work_log_payload(log)})


def _attach_attachment_counts(logs):
    """Set ``attachment_count`` on each log of the page with one grouped query for just these rows."""
    logs = list(logs)
    counts = dict(
        BatteryInterventionAttachment.objects.filter(intervention_id__in=[log.pk for log in logs])
        .values_list('intervention_id').annotate(n=Count('id'))
    ) if logs else {}
    for log in logs:
        log.attachment_count = counts.get(log.pk, 0)
    return logs


def _get_filtered_logs(request):
    spv = request.session.get("selected_project")
    qs = BatteryInterventionLog.objects.select_related('reported_by').all()

    if spv:
        qs = qs.filter(depot=spv)

    status_filter = request.GET.get('status', '')
    severity_filter = request.GET.get('severity', '')
    alarm_filter = request.GET.get('alarm_type', '')
    date_from = request.GET.get('date_from', '')
    date_to = request.GET.get('date_to', '')
    search = request.GET.get('search', '').strip()
    overdue_filter = request.GET.get('overdue') == '1'

    # Past the target closure date and not yet resolved or closed.
    overdue_q = _overdue_q()

    if overdue_filter:
        qs = qs.filter(overdue_q)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if alarm_filter:
        qs = qs.filter(alarm_filter_q(alarm_filter))
    if date_from:
        qs = qs.filter(issue_reported_date__gte=date_from)
    if date_to:
        qs = qs.filter(issue_reported_date__lte=date_to)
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

    # Total, critical and overdue in a single query.
    counts = qs.aggregate(
        total=Count('id'),
        critical=Count('id', filter=Q(severity='critical')),
        overdue=Count('id', filter=overdue_q),
    )
    total, critical_count, overdue_count = counts['total'], counts['critical'], counts['overdue']

    # Overdue issues first (the most overdue at the top), then newest reported; id breaks ties so the
    # order (and therefore the paging) is stable.
    logs = qs.annotate(
        _not_overdue=Case(When(overdue_q, then=Value(0)), default=Value(1), output_field=IntegerField()),
        _overdue_target=Case(When(overdue_q, then=F('target_closure_date')), output_field=DateField()),
    ).order_by('_not_overdue', F('_overdue_target').asc(nulls_last=True), '-issue_reported_date', '-id')

    # Optional column sort chosen from the table header. It runs in the database, so it orders the
    # whole result set, not just the page on screen. Without it the default order above applies.
    sort_key = request.GET.get('sort', '')
    sort_dir = 'desc' if request.GET.get('dir') == 'desc' else 'asc'
    if sort_key in SORTABLE_COLUMNS:
        field = SORTABLE_COLUMNS[sort_key]
        if sort_key == 'severity':
            logs = logs.annotate(_sort_rank=_rank_case('severity', SEVERITY_ORDER))
            field = '_sort_rank'
        elif sort_key == 'status':
            logs = logs.annotate(_sort_rank=_rank_case('status', STATUS_ORDER))
            field = '_sort_rank'
        fields = field if isinstance(field, tuple) else (field,)
        exprs = [F(f).desc(nulls_last=True) if sort_dir == 'desc' else F(f).asc(nulls_last=True) for f in fields]
        logs = logs.order_by(*exprs, '-id')
    else:
        sort_key = ''
    paginator = Paginator(logs, 50)
    paginator.count = total                      # already known; saves a COUNT query
    page_number = request.GET.get('page') or 1
    # Right after a ticket is logged the page opens on the page that holds it (``focus`` = its issue id),
    # so a ticket dated days back is not left behind on a later page. The position is read from the
    # list in its own ordering, so it stays right whatever that ordering is.
    focus = (request.GET.get('focus') or '').strip()
    if focus and not request.GET.get('page'):
        # A plain list, not .iterator(): that opens a server-side cursor, which fails with
        # "cursor ... does not exist" behind a connection pooler / when the loop exits early.
        issue_ids = list(logs.values_list('issue_id', flat=True))
        position = issue_ids.index(focus) if focus in issue_ids else None
        if position is not None:
            page_number = position // paginator.per_page + 1
    page_obj = paginator.get_page(page_number)
    _attach_attachment_counts(page_obj.object_list)
    params = request.GET.copy()
    params.pop('page', None)
    params.pop('focus', None)
    query_string = params.urlencode()
    params.pop('sort', None)
    params.pop('dir', None)
    sort_query_string = params.urlencode()

    return {
        'logs': page_obj.object_list,
        'page_obj': page_obj,
        'query_string': query_string,
        'sort_query_string': sort_query_string,
        'sort_key': sort_key,
        'sort_dir': sort_dir,
        'total': total,
        'critical_count': critical_count,
        'status_filter': status_filter,
        'severity_filter': severity_filter,
        'alarm_filter': normalise_alarm(alarm_filter),
        'date_from': date_from,
        'date_to': date_to,
        'search': search,
        'overdue_filter': overdue_filter,
        'overdue_count': overdue_count,
        'status_choices': BatteryInterventionLog._meta.get_field('status').choices,
        'severity_choices': BatteryInterventionLog._meta.get_field('severity').choices,
        # (stored value, display name) pairs: the full alarm list plus any free-text values in the data
        # Scoped to the selected project, so another project's free-text names never show here.
        'alarm_choices': alarm_filter_options(
            (BatteryInterventionLog.objects.filter(depot=spv) if spv else BatteryInterventionLog.objects.all())
            .exclude(alarm_type__isnull=True)
            .exclude(alarm_type__exact='')
            .values_list('alarm_type', flat=True)
            .distinct()
        ),
        'spv': spv,
    }


def _get_attachments_html(log):
    """Generate HTML for displaying attachments"""
    attachments = log.attachments.all()
    if not attachments:
        return '<p class="text-sm text-gray-500">No attachments</p>'
    
    html_parts = []
    for att in attachments:
        filename = att.file.name.split('/')[-1]
        html_parts.append(f'''
            <div class="flex items-center justify-between p-2 bg-blue-50 border border-blue-200 rounded text-sm">
                <div>
                    <p class="font-medium text-blue-900">{filename}</p>
                    <p class="text-xs text-gray-600">Uploaded: {att.uploaded_at.strftime('%Y-%m-%d %H:%M')}</p>
                </div>
                <a href="{att.file.url}" download class="text-blue-600 hover:text-blue-900">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 16v-4m0 0V8m0 4h4m-4 0H8"/>
                    </svg>
                </a>
            </div>
        ''')
    
    return ''.join(html_parts)


@login_required
def battery_intervention_logs(request):
    context = _get_filtered_logs(request)

    initial = {
        'issue_reported_date': timezone.localdate(),
        'reported_by': request.user,
    }
    spv = context.get('spv')
    # Each dropdown list is read once and shared by the forms that need it.
    model_choices = model_type_choices()
    depot_choices = depot_choices_for(spv)
    resolver_choices = _get_resolver_choices(project_name=spv)
    context.update({
        'first_notice_form': FirstNoticeForm(
            prefix='first_notice', initial=initial, project_name=spv,
            model_choices=model_choices, depot_choices=depot_choices),
        'rca_form': RCAUpdateForm(prefix='rca'),
        'intervention_form': InterventionOperationalForm(
            prefix='intervention', project_name=spv, resolver_choices=resolver_choices),
        'risk_form': RiskAssessmentForm(prefix='risk'),
        'capa_form': CAPAActionForm(prefix='capa'),
        'lessons_form': LessonsLearnedForm(prefix='lessons'),
        'current_user_display': _current_user_display(request.user),
        'review_offsets_json': json.dumps(BatteryInterventionLog.REVIEW_OFFSET_DAYS),
        'alarm_severity_json': json.dumps(BatteryInterventionLog.ALARM_DEFAULT_SEVERITY),
        'target_days_json': json.dumps(BatteryInterventionLog.TARGET_CLOSURE_DAYS),
        'risk_defaults_json': json.dumps(RISK_DEFAULTS_BY_ALARM),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


def _find_duplicate_ticket(spv, cleaned):
    """An existing ticket for the same vehicle, alarm type and reported day in this project, or None."""
    vehicle = (cleaned.get('vehicle_number') or '').strip()
    reported = cleaned.get('issue_reported_date')
    alarm = (cleaned.get('alarm_type') or '').strip()
    if not vehicle or not reported:
        return None
    qs = BatteryInterventionLog.objects.filter(vehicle_number__iexact=vehicle, issue_reported_date=reported)
    if cleaned.get('ticket_type') == BatteryInterventionLog.TICKET_PM:
        # Planned maintenance repeats only for the same category; it never clashes with a fault.
        qs = qs.filter(ticket_type=BatteryInterventionLog.TICKET_PM, pm_category=cleaned.get('pm_category') or '')
    else:
        qs = qs.filter(alarm_filter_q(alarm)).exclude(ticket_type=BatteryInterventionLog.TICKET_PM)
    if spv:
        qs = qs.filter(depot=spv)
    return qs.order_by('-id').first()


@login_required
@require_POST
def battery_intervention_first_notice_create(request):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    spv = request.session.get("selected_project")
    form = FirstNoticeForm(request.POST, prefix='first_notice', project_name=spv)

    if form.is_valid():
        # The same vehicle, alarm and day already has a ticket: stop and let the user open it
        # instead of logging a duplicate. They can still confirm ("Create anyway") for a genuine
        # second ticket; the page then re-sends the form with ``confirm_duplicate=1``.
        # Only checked inside a selected project: without one the match would span every project and
        # could block a legitimate ticket in another. (The page also disables the submit button while
        # a save is in flight, which covers an accidental double click.)
        if spv and request.POST.get('confirm_duplicate') != '1':
            existing = _find_duplicate_ticket(spv, form.cleaned_data)
            if existing is not None:
                return JsonResponse({
                    'success': False,
                    'duplicate': True,
                    'errors': {},
                    'existing': {
                        'id': existing.id,
                        'issue_id': existing.issue_id,
                        'status': existing.get_status_display(),
                        'reported_date': existing.issue_reported_date.isoformat() if existing.issue_reported_date else '',
                        'vehicle_number': existing.vehicle_number,
                        'alarm_type': existing.alarm_type or '',
                        'alarm_type_label': existing.alarm_display,
                    },
                }, status=409)

        log = form.save(commit=False)
        log.reported_by = request.user
        if spv:
            log.depot = spv
        log.save(user=request.user)

        files = request.FILES.getlist('attachmentFile')
        for file in files:
            BatteryInterventionAttachment.objects.create(
                intervention=log,
                file=file,
                uploaded_by=request.user
            )

        failed_fixes = []
        try:
            failed_fixes = flag_failed_fixes(log, actor=request.user)
        except Exception as exc:
            logger.exception("Could not check for failed fixes after creating %s: %s", log.issue_id, exc)

        try:
            email_result = cns_email_service.send_battery_intervention_alert(log)
            if not email_result.get('success'):
                logger.error(
                    "Battery intervention email alert failed for %s: %s",
                    log.issue_id,
                    email_result,
                )
            else:
                logger.info(
                    "Battery intervention email alert sent for %s",
                    log.issue_id,
                )
        except Exception as exc:
            logger.exception(
                "Exception while sending battery intervention email alert for %s: %s",
                log.issue_id,
                exc,
            )

        if is_ajax:
            return JsonResponse({
                'success': True,
                'log_id': log.id,
                'issue_id': log.issue_id,
                'message': 'First notice saved.',
                'auto_dates': _auto_dates_payload(log),
                'failed_fixes': failed_fixes,
                'row_html': _render_log_row(request, log),
            })
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    if is_ajax:
        errors = {field: list(errs) for field, errs in form.errors.items()}
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    context = _get_filtered_logs(request)
    initial = {
        'issue_reported_date': timezone.localdate(),
        'reported_by': request.user,
    }
    context.update({
        'first_notice_form': form,
        'rca_form': RCAUpdateForm(prefix='rca'),
        'intervention_form': InterventionOperationalForm(prefix='intervention', project_name=context.get('spv')),
        'risk_form': RiskAssessmentForm(prefix='risk'),
        'capa_form': CAPAActionForm(prefix='capa'),
        'lessons_form': LessonsLearnedForm(prefix='lessons'),
        'show_create_modal': True,
        'current_user_display': _current_user_display(request.user),
        'create_form': BatteryInterventionLogForm(prefix='create', initial=initial, project_name=context.get('spv')),
        'edit_form': BatteryInterventionLogForm(prefix='edit', project_name=context.get('spv')),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


@login_required
@require_POST
def battery_intervention_first_notice_update(request, log_id):
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    spv = request.session.get("selected_project")
    form = FirstNoticeForm(request.POST, instance=log, prefix='first_notice', project_name=spv)

    if form.is_valid():
        updated_log = form.save(commit=False)
        if spv:
            updated_log.depot = spv
        updated_log.save(user=request.user)

        files = request.FILES.getlist('attachmentFile')
        for file in files:
            BatteryInterventionAttachment.objects.create(
                intervention=updated_log,
                file=file,
                uploaded_by=request.user
            )
        return JsonResponse({
            'success': True,
            'message': 'First notice updated.',
            'log_id': updated_log.id,
            'issue_id': updated_log.issue_id,
            'auto_dates': _auto_dates_payload(updated_log),
        })

    errors = {field: list(errs) for field, errs in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)


@login_required
@require_POST
def battery_intervention_rca_update(request, log_id):
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    form = RCAUpdateForm(request.POST, instance=log, prefix='rca')

    if form.is_valid():
        form.save()
        return JsonResponse({'success': True, 'message': 'RCA saved.'})

    errors = {field: list(errs) for field, errs in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)


@login_required
@require_POST
def battery_intervention_intervention_update(request, log_id):
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    spv = request.session.get("selected_project")
    form = InterventionOperationalForm(request.POST, instance=log, prefix='intervention', project_name=spv)

    if form.is_valid():
        updated_log = form.save(commit=False)
        updated_log.save(user=request.user)
        return JsonResponse({'success': True, 'message': 'Intervention details saved.'})

    errors = {field: list(errs) for field, errs in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)


@login_required
@require_POST
def battery_intervention_risk_assessment_save(request, log_id):
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)

    # Use get-or-build so we never INSERT a bare row with null numeric fields.
    # get_or_create would call RiskAssessment.save() immediately with nulls,
    # which crashes rpn_score = likelihood * severity * detectability.
    try:
        instance = RiskAssessment.objects.get(intervention=log)
    except RiskAssessment.DoesNotExist:
        instance = RiskAssessment(intervention=log)

    form = RiskAssessmentForm(request.POST, instance=instance, prefix='risk')

    if form.is_valid():
        risk = form.save(commit=False)
        risk.intervention = log
        if not risk.created_by:
            risk.created_by = request.user
        risk.save()
        return JsonResponse({'success': True, 'message': 'Risk assessment saved.'})

    errors = {field: list(errs) for field, errs in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)



@login_required
@require_POST
def battery_intervention_capa_save(request, log_id):
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    capa_id = request.POST.get('capa_id')
    if capa_id:
        instance = get_object_or_404(CAPAAction, pk=capa_id, intervention=log)
    else:
        instance = CAPAAction(intervention=log)

    form = CAPAActionForm(request.POST, instance=instance, prefix='capa')

    if form.is_valid():
        capa = form.save(commit=False)
        capa.intervention = log
        if not capa.created_by:
            capa.created_by = request.user
        capa.save()
        return JsonResponse({'success': True, 'message': 'CAPA saved.', 'capa_id': capa.id,
                             'capa_actions': _capa_list_payload(log)})

    errors = {field: list(errs) for field, errs in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)


@login_required
@require_POST
def battery_intervention_capa_delete(request, log_id, capa_id):
    """Remove one CAPA action (for example one added by mistake)."""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    get_object_or_404(CAPAAction, pk=capa_id, intervention=log).delete()
    return JsonResponse({'success': True, 'message': 'Action removed.', 'capa_actions': _capa_list_payload(log)})


@login_required
@require_POST
def battery_intervention_lessons_save(request, log_id):
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    instance, created = LessonsLearned.objects.get_or_create(intervention=log)
    form = LessonsLearnedForm(request.POST, instance=instance, prefix='lessons')

    if form.is_valid():
        lessons = form.save(commit=False)
        if created and not lessons.recurrence_count:
            # Earlier occurrences of the same alarm on this vehicle in the last month.
            lessons.recurrence_count = recurrence_count(
                log.vehicle_number, log.alarm_type, log.issue_reported_date, exclude_pk=log.pk)
        if not lessons.created_by:
            lessons.created_by = request.user
        lessons.save()
        return JsonResponse({'success': True, 'message': 'Lessons learned saved.'})

    errors = {field: list(errs) for field, errs in form.errors.items()}
    return JsonResponse({'success': False, 'errors': errors}, status=400)


@login_required
@require_POST
def battery_intervention_log_create(request):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    spv = request.session.get("selected_project")
    form = BatteryInterventionLogForm(request.POST, prefix='create', project_name=spv)

    if form.is_valid():
        log = form.save(commit=False)
        log.reported_by = request.user
        if spv:
            log.depot = spv
        log.save(user=request.user)

        # Handle file uploads
        files = request.FILES.getlist('attachmentFile')
        print(f"[DEBUG] Received {len(files)} files for log {log.issue_id}")
        for idx, file in enumerate(files):
            print(f"[DEBUG] File {idx+1}: {file.name} ({file.size} bytes)")
            BatteryInterventionAttachment.objects.create(
                intervention=log,
                file=file,
                uploaded_by=request.user
            )
        print(f"[DEBUG] Created {log.attachments.count()} attachments for log {log.issue_id}")

        try:
            email_result = cns_email_service.send_battery_intervention_alert(log)
            if not email_result.get('success'):
                logger.error(
                    "Battery intervention email alert failed for %s: %s",
                    log.issue_id,
                    email_result,
                )
            else:
                logger.info(
                    "Battery intervention email alert sent for %s",
                    log.issue_id,
                )
        except Exception as exc:
            logger.exception(
                "Exception while sending battery intervention email alert for %s: %s",
                log.issue_id,
                exc,
            )

        if is_ajax:
            return JsonResponse({'success': True, 'message': 'Log created successfully.'})
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    if is_ajax:
        errors = {field: list(errs) for field, errs in form.errors.items()}
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    context = _get_filtered_logs(request)
    initial = {
        'issue_reported_date': timezone.localdate(),
        'reported_by': request.user,
    }
    context.update({
        'create_form': form,
        'edit_form': BatteryInterventionLogForm(prefix='edit', project_name=context.get('spv')),
        'show_create_modal': True,
        'current_user_display': _current_user_display(request.user),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


@login_required
@require_POST
def battery_intervention_log_update(request, log_id):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    spv = request.session.get("selected_project")
    form = BatteryInterventionLogForm(request.POST, instance=log, prefix='edit', project_name=spv)

    if form.is_valid():
        updated_log = form.save(commit=False)
        if not updated_log.reported_by:
            updated_log.reported_by = request.user
        if spv:
            updated_log.depot = spv
        updated_log.save(user=request.user)

        # Handle file uploads
        files = request.FILES.getlist('attachmentFile')
        print(f"[DEBUG] Received {len(files)} files for log {log.issue_id} (update)")
        for idx, file in enumerate(files):
            print(f"[DEBUG] File {idx+1}: {file.name} ({file.size} bytes)")
            BatteryInterventionAttachment.objects.create(
                intervention=updated_log,
                file=file,
                uploaded_by=request.user
            )
        print(f"[DEBUG] Log {log.issue_id} now has {updated_log.attachments.count()} total attachments")

        if is_ajax:
            return JsonResponse({'success': True, 'message': 'Log updated successfully.'})
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    if is_ajax:
        errors = {field: list(errs) for field, errs in form.errors.items()}
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    context = _get_filtered_logs(request)
    initial = {'issue_reported_date': timezone.localdate()}
    context.update({
        'create_form': BatteryInterventionLogForm(prefix='create', initial=initial, project_name=context.get('spv')),
        'edit_form': form,
        'edit_log_id': log_id,
        'edit_issue_id': log.issue_id,
        'show_edit_modal': True,
        'current_user_display': _current_user_display(request.user),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


@login_required
@require_POST
def battery_intervention_log_delete(request, log_id):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if not (request.user.is_staff or request.user.is_superuser):
        if is_ajax:
            return JsonResponse(
                {'success': False, 'errors': {'__all__': ['You do not have permission to delete logs.']}},
                status=403,
            )
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    issue_id = log.issue_id
    log.delete()

    if is_ajax:
        return JsonResponse({'success': True, 'message': f'Log {issue_id} deleted.'})
    return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')


@login_required
def battery_intervention_log_attachments(request, log_id):
    """Fetch attachments for a log as JSON"""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    attachments = log.attachments.all()
    
    attachment_list = [
        {
            'id': att.id,
            'filename': att.file.name.split('/')[-1],
            'url': att.file.url,
            'uploaded_at': att.uploaded_at.isoformat(),
            'uploaded_by': att.uploaded_by.get_full_name() if att.uploaded_by else 'Unknown',
        }
        for att in attachments
    ]
    
    return JsonResponse({
        'success': True,
        'attachments': attachment_list
    })


HISTORY_NOTES_SHOWN = 5   # newest auto-recorded occurrence notes listed in a ticket's status history


def _history_rows(log, status_names):
    """The ticket's history as ``(change, entry)`` pairs, oldest first, plus how many occurrence notes are hidden.

    Real status changes are always kept. The daily occurrence notes the auto-scan records on a long-running
    fault would push those out of view, so only the newest few notes are listed.
    """
    def entry(change):
        return {
            'from': status_names.get(change.from_status, change.from_status) if change.from_status else '',
            'to': status_names.get(change.to_status, change.to_status),
            'to_value': change.to_status,
            'by': (change.changed_by.get_full_name() or change.changed_by.username) if change.changed_by else 'System',
            'at': timezone.localtime(change.changed_at).strftime('%d %b %Y, %I:%M %p'),
            'note': change.note,
        }

    history = log.status_history.select_related('changed_by')
    changes = list(history.filter(note=''))
    notes = history.exclude(note='')
    latest_notes = list(notes[:HISTORY_NOTES_SHOWN])
    merged = sorted(changes + latest_notes, key=lambda c: (c.changed_at, c.id))
    hidden = notes.count() - len(latest_notes)
    return [(c, entry(c)) for c in merged], hidden


def _hidden_notes_row(hidden):
    return {'from': '', 'to': '', 'by': '', 'at': '', 'note': f'{hidden} earlier auto-recorded occurrence(s) not shown'}


def _status_history(log, status_names):
    """Every real status change plus the newest few auto-recorded occurrence notes, newest first."""
    pairs, hidden = _history_rows(log, status_names)
    rows = [{k: v for k, v in e.items() if k != 'to_value'} for _, e in reversed(pairs)]
    if hidden > 0:
        rows.append(_hidden_notes_row(hidden))
    return rows


def _status_timeline(log, status_names):
    """The same history oldest first, for the route-style timeline in the details popup.

    ``kind`` is ``stop`` for a status change and ``note`` for an auto-recorded occurrence. A stop carries
    the time since the previous stop. A last ``hidden`` row says how many older notes are not listed.
    """
    pairs, hidden = _history_rows(log, status_names)
    timeline, previous_stop = [], None
    for change, entry in pairs:
        if change.note:
            timeline.append({**entry, 'kind': 'note', 'since_previous': ''})
            continue
        gap = _duration_label(change.changed_at - previous_stop.changed_at) if previous_stop else ''
        timeline.append({**entry, 'kind': 'stop', 'since_previous': gap})
        previous_stop = change
    if hidden > 0:
        timeline.append({**_hidden_notes_row(hidden), 'kind': 'hidden', 'since_previous': ''})
    return timeline


@login_required
def battery_intervention_log_details_api(request, log_id):
    """Fetch full log details as JSON for modal"""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    status_names = dict(BatteryInterventionLog.STATUS_CHOICES)
    
    return JsonResponse({
        'success': True,
        'log': {
            'id': log.id,
            'issue_id': log.issue_id,
            'issue_reported_date': log.issue_reported_date.strftime('%b %d, %Y'),
            'issue_resolved_date': log.issue_resolved_date.strftime('%b %d, %Y') if log.issue_resolved_date else '—',
            'vehicle_number': log.vehicle_number,
            'vehicle_model': log.vehicle_model or '—',
            'depot': log.depot,
            'project_depot': log.project_depot or '—',
            'alarm_type': log.alarm_display or '—',
            'ticket_type': log.ticket_type,
            'pm_category': log.pm_category,
            'severity': log.get_severity_display(),
            'severity_value': log.severity,
            'priority': log.get_priority_display() if log.priority else '',
            'status': log.get_status_display(),
            'status_value': log.status,
            'issue': log.issue or 'No description available',
            'cause': log.cause or 'Not specified',
            'rca_methodology': log.rca_methodology or '—',
            'solution': log.solution or 'Not specified',
            'observation': log.observation or 'Not specified',
            'preventive_measures': log.preventive_measures or 'Not specified',
            'downtime_hours': log.downtime_hours or 'Not recorded',
            'remarks': log.remarks or 'No remarks',
            'reported_by': log.reported_by.get_full_name() if log.reported_by else '—',
            'resolved_by': log.resolved_by or 'Not specified',
            'rca_category': log.get_rca_category_display() if log.rca_category else '—',
            'effectiveness_check': log.get_effectiveness_check_display(),
            'battery_pack_id_serial_number': log.battery_pack_id_serial_number or '—',
            'asset_tag': log.asset_tag or '—',
            'affected_quantity': log.affected_quantity if log.affected_quantity is not None else '—',
            'fault_code': log.fault_code or '—',
            'target_closure_date': log.target_closure_date.strftime('%b %d, %Y') if log.target_closure_date else '—',
            'owner': log.owner or '—',
            'reinspection_date': log.reinspection_date.strftime('%b %d, %Y') if log.reinspection_date else '—',
            'vehicle_history': _vehicle_history(log),
            **_acknowledgement_payload(log),
            **_work_log_payload(log),
            'status_history': _status_timeline(log, status_names),
        }
    })


@login_required
def battery_intervention_logs_download_csv(request):
    """Download filtered battery intervention logs as CSV"""
    spv = request.session.get("selected_project")
    qs = BatteryInterventionLog.objects.select_related('reported_by', 'acknowledged_by').prefetch_related('work_logs')

    if spv:
        qs = qs.filter(depot=spv)

    status_filter = request.GET.get('status', '')
    severity_filter = request.GET.get('severity', '')
    alarm_filter = request.GET.get('alarm_type', '')
    date_from = request.GET.get('date_from', '')
    date_to = request.GET.get('date_to', '')
    search = request.GET.get('search', '').strip()

    # Same filters as the page, so the file holds exactly the rows the table is showing.
    if request.GET.get('overdue') == '1':
        qs = qs.filter(_overdue_q())
    if status_filter:
        qs = qs.filter(status=status_filter)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if alarm_filter:
        qs = qs.filter(alarm_filter_q(alarm_filter))
    # An unparsable date is ignored rather than failing the download.
    if _parse_date(date_from, None):
        qs = qs.filter(issue_reported_date__gte=date_from)
    if _parse_date(date_to, None):
        qs = qs.filter(issue_reported_date__lte=date_to)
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

    logs = qs.order_by('-issue_reported_date', '-id')

    # Create CSV response
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="battery_intervention_logs.csv"'
    response.write('\uFEFF')        # BOM: Excel reads the file as UTF-8

    writer = csv.writer(response)

    def cell(value):
        """One CSV cell. Most of these are typed by users, so text that starts like a formula is neutralised."""
        if value is None:
            return ''
        if hasattr(value, 'isoformat'):
            value = value.isoformat()
        return safe_text(value)

    writer.writerow([
        'No.',
        'Reported Date',
        'Vehicle',
        'Depot',
        'Project Depot',
        'Alarm Type',
        'Battery Pack ID / Serial Number',
        'Asset Tag',
        'Affected Quantity (Cells/Packs)',
        'Fault Code',
        'Target Closure Date',
        'Owner',
        'Re-inspection Date',
        'RCA Methodology',
        'Issue',
        'RCA Category',
        'Severity',
        'Status',
        'Reported By',
        *export_columns.HEADERS,
        'Remarks'
    ])

    for idx, log in enumerate(logs, 1):
        writer.writerow([cell(v) for v in [
            idx,
            log.issue_reported_date,
            log.vehicle_number,
            log.depot,
            log.project_depot or '',
            log.alarm_display,
            log.battery_pack_id_serial_number or '',
            log.asset_tag or '',
            log.affected_quantity if log.affected_quantity is not None else '',
            log.fault_code or '',
            log.target_closure_date or '',
            log.owner or '',
            log.reinspection_date or '',
            log.rca_methodology or '',
            log.issue or '',
            log.get_rca_category_display() if log.rca_category else '',
            log.get_severity_display(),
            log.get_status_display(),
            log.reported_by.get_full_name() if log.reported_by else '',
            *export_columns.columns(log),
            log.remarks or ''
        ]])

    return response


@login_required
@require_POST
def battery_intervention_add_resolver(request):
    """Add a new name to the ResolverName curated list (AJAX endpoint)."""
    from vehicle.models.resolver_name import ResolverName
    name = (request.POST.get('name') or '').strip()
    if not name:
        return JsonResponse({'success': False, 'error': 'Name cannot be empty.'}, status=400)
    if len(name) > 150:
        return JsonResponse({'success': False, 'error': 'Name too long (max 150 chars).'}, status=400)
    obj, created = ResolverName.objects.get_or_create(
        name=name,
        defaults={'is_active': True},
    )
    if not created and not obj.is_active:
        obj.is_active = True
        obj.save(update_fields=['is_active'])
    # Associate with active project if provided and not already set
    project = (request.POST.get('project') or '').strip() or request.session.get('selected_project') or ''
    if project and not obj.project:
        obj.project = project
        obj.save(update_fields=['project'])
    return JsonResponse({'success': True, 'name': obj.name, 'created': created})
