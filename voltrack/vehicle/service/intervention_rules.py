"""
Business rules shared by the battery intervention form, its suggestions API and the
overdue digest: what counts as the same alarm, how far back to look, and how many
times an issue has recurred.
"""
import logging
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from django.db.models import Q, Value
from django.db.models.functions import Lower, Replace, Upper

from django.utils import timezone

from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

logger = logging.getLogger(__name__)

# How far back a vehicle's earlier issues are shown / counted as a repeat. Anything older
# is no longer relevant to the issue being logged.
HISTORY_MONTHS = 3
# Recurrence count = earlier occurrences of the same alarm on the same vehicle within this window.
RECURRENCE_MONTHS = 1

# Alarm types that describe the same underlying problem. Auto-generated logs use the short
# names (temperature, voltage_imbalance...) while the manual form offers its own list, so a
# repeat must be matched across both.
ALARM_FAMILIES = (
    frozenset({'temperature', 'temperature_overheating', 'thermal_runaway'}),
    frozenset({'voltage_imbalance', 'soc_imbalance', 'cell_imbalance'}),
)


# Plain-English names for alarm codes, for titles, emails and lists. Covers both the names the
# daily auto-scan writes and the ones on the manual form. Unknown codes fall back to a tidied version.
ALARM_LABELS = {
    'temperature': 'High temperature',
    'temperature_overheating': 'High temperature',
    'thermal_runaway': 'Thermal runaway',
    'soc_jump_drop': 'SOC jumps/drops',
    'voltage_imbalance': 'Voltage imbalance',
    'soc_imbalance': 'SOC imbalance',
    'cell_imbalance': 'Cell imbalance',
    'bms_fault': 'BMS fault',
    'overcharge': 'Overcharge',
    'over_discharge': 'Over-discharge',
    'capacity_degradation': 'Capacity degradation',
    'leakage': 'Leakage',
    'physical_damage': 'Physical damage',
    'insulation_failure': 'Insulation failure',
    'other': 'Other',
}


def alarm_label(alarm):
    """Readable name for an alarm code ('soc_jump_drop' -> 'SOC jumps/drops'); '' when blank."""
    key = (alarm or '').strip().lower().replace(' ', '_')
    if not key:
        return ''
    return ALARM_LABELS.get(key) or key.replace('_', ' ').capitalize()


def normalise_vehicle(value):
    return ''.join((value or '').split()).upper()


def alarm_key(alarm):
    return (alarm or '').strip().lower().replace(' ', '_')


def alarm_group(alarm):
    """The set of alarm keys that count as the same problem as ``alarm`` (empty if no alarm)."""
    key = alarm_key(alarm)
    for family in ALARM_FAMILIES:
        if key in family:
            return family
    return frozenset({key}) if key else frozenset()


def with_alarm_key(qs, field='alarm_type'):
    """Annotate ``_alarm_key`` so alarms can be compared ignoring case and spaces.
    ``field`` is the alarm column, e.g. ``'intervention__alarm_type'`` for a related model."""
    return qs.annotate(_alarm_key=Lower(Replace(field, Value(' '), Value('_'))))


def vehicle_logs(vehicle_number):
    """Logs for a vehicle, matching regardless of case or spaces ("MH 18 BZ 3032" == "MH18BZ3032")."""
    wanted = normalise_vehicle(vehicle_number)
    return BatteryInterventionLog.objects.annotate(
        _vn=Upper(Replace('vehicle_number', Value(' '), Value('')))
    ).filter(_vn=wanted)


def history_start(ref_date):
    return ref_date - relativedelta(months=HISTORY_MONTHS)


def recurrence_start(ref_date):
    return ref_date - relativedelta(months=RECURRENCE_MONTHS)


def recurrence_count(vehicle_number, alarm, ref_date=None, exclude_pk=None):
    """Earlier logs of the same alarm on this vehicle within the recurrence window before ``ref_date``."""
    group = alarm_group(alarm)
    if not vehicle_number or not group:
        return 0
    ref_date = ref_date or date.today()
    qs = with_alarm_key(vehicle_logs(vehicle_number)).filter(
        _alarm_key__in=group,
        issue_reported_date__gte=recurrence_start(ref_date),
        issue_reported_date__lte=ref_date,
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.count()


def open_logs_for(vehicle_number, alarm, include_closed=False):
    """Logs for this vehicle whose alarm is the same problem as ``alarm`` (any name in its family).
    By default only open ones; ``include_closed=True`` returns every status so the caller can filter."""
    group = alarm_group(alarm)
    if not vehicle_number or not group:
        return BatteryInterventionLog.objects.none()
    qs = with_alarm_key(vehicle_logs(vehicle_number)).filter(_alarm_key__in=group)
    if not include_closed:
        qs = qs.exclude(status__in=BatteryInterventionLog.RESOLUTION_STATUSES)
    return qs


def last_resolved_occurrence(vehicle_number, alarm, ref_date, exclude_pk=None):
    """Most recent resolved/closed log of the same problem on this vehicle, resolved within the
    recurrence window before ``ref_date`` (None when there is none). Used to link a repeat to its origin."""
    group = alarm_group(alarm)
    if not vehicle_number or not group or not ref_date:
        return None
    start = recurrence_start(ref_date)
    qs = with_alarm_key(vehicle_logs(vehicle_number)).filter(
        _alarm_key__in=group,
        status__in=BatteryInterventionLog.RESOLUTION_STATUSES,
    ).filter(
        Q(issue_resolved_date__gte=start, issue_resolved_date__lte=ref_date)
        | Q(issue_resolved_date__isnull=True, resolved_at__date__gte=start, resolved_at__date__lte=ref_date)
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.order_by('-issue_resolved_date', '-id').first()


def overdue_logs(today=None):
    """Logs past their target closure date that are not yet resolved or closed."""
    today = today or date.today()
    return BatteryInterventionLog.objects.filter(
        target_closure_date__lt=today,
    ).exclude(
        status__in=BatteryInterventionLog.RESOLUTION_STATUSES,
    ).order_by('target_closure_date', 'issue_reported_date')


# An issue that comes back within this many days of being resolved means the fix did not hold.
EFFECTIVENESS_WINDOW_DAYS = BatteryInterventionLog.REVIEW_OFFSET_DAYS['effectiveness_review_date']


def fix_date(log):
    """The date an issue was resolved (falls back to when it entered Resolved for older rows)."""
    if log.issue_resolved_date:
        return log.issue_resolved_date
    return timezone.localtime(log.resolved_at).date() if log.resolved_at else None


def recent_fixes(vehicle_number, alarm, ref_date, exclude_pk=None):
    """Resolved logs for the same problem on this vehicle, resolved within the effectiveness window."""
    group = alarm_group(alarm)
    if not vehicle_number or not group or not ref_date:
        return []
    start = ref_date - timedelta(days=EFFECTIVENESS_WINDOW_DAYS)
    qs = with_alarm_key(vehicle_logs(vehicle_number)).filter(
        _alarm_key__in=group,
        status__in=BatteryInterventionLog.RESOLUTION_STATUSES,
    ).filter(
        Q(issue_resolved_date__gte=start, issue_resolved_date__lte=ref_date)
        | Q(issue_resolved_date__isnull=True, resolved_at__date__gte=start, resolved_at__date__lte=ref_date)
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return list(qs.order_by('-issue_resolved_date', '-id'))


def flag_failed_fixes(new_log, actor=None):
    """
    A new issue that repeats a problem resolved within the last few days means that fix did not hold:
    mark the earlier log's effectiveness Ineffective, note why, and tell the people who handled it.
    Returns the issue ids that were flagged.
    """
    from django.urls import reverse

    from dashboard.services.notificationservice import create_notification

    flagged = []
    for fix in recent_fixes(new_log.vehicle_number, new_log.alarm_type, new_log.issue_reported_date,
                            exclude_pk=new_log.pk):
        if fix.effectiveness_check == 'ineffective':
            continue
        days = (new_log.issue_reported_date - fix_date(fix)).days
        note = (
            f"[{timezone.localdate():%d %b %Y}] Fix did not hold: the same problem came back as "
            f"{new_log.issue_id} {days} day(s) after this was resolved."
        )
        BatteryInterventionLog.objects.filter(pk=fix.pk).update(
            effectiveness_check='ineffective',
            remarks=f"{fix.remarks}\n{note}" if fix.remarks else note,
            updated_at=timezone.now(),
        )
        people = {u.pk: u for u in (fix.reported_by, fix.closed_by, fix.last_updated_by) if u}
        if actor is not None:
            people.pop(actor.pk, None)
        for user in people.values():
            try:
                create_notification(
                    user,
                    f"Fix did not hold: {fix.issue_id}",
                    f"{new_log.vehicle_number} had the same problem again ({new_log.issue_id}) {days} day(s) after "
                    f"{fix.issue_id} was resolved. Its effectiveness is now marked Ineffective.",
                    'warning',
                    f"{reverse('vehicle:battery_intervention_logs')}?search={new_log.issue_id}",
                )
            except Exception:  # a notification problem must never block saving the new issue
                logger.exception("Could not notify %s about failed fix %s", user, fix.issue_id)
        flagged.append(fix.issue_id)
    return flagged


# Suggested risk assessment for each alarm (hazard type, scope, then likelihood / severity / detectability
# on the form's 1-5 scales). Only ever offered when the risk step is still blank; the user can change any of it.
_THERMAL = {'hazard_type': 'thermal_overheating', 'hazard_scope': 'pack'}
_IMBALANCE = {'hazard_type': 'cell_imbalance', 'hazard_scope': 'pack', 'likelihood': 3, 'severity': 3, 'detectability': 3}
RISK_DEFAULTS_BY_ALARM = {
    'thermal_runaway': {**_THERMAL, 'likelihood': 3, 'severity': 5, 'detectability': 3},
    'temperature_overheating': {**_THERMAL, 'likelihood': 3, 'severity': 4, 'detectability': 2},
    'temperature': {**_THERMAL, 'likelihood': 3, 'severity': 4, 'detectability': 2},
    'bms_fault': {'hazard_type': 'bms_failure', 'hazard_scope': 'vehicle', 'likelihood': 3, 'severity': 3, 'detectability': 3},
    'cell_imbalance': _IMBALANCE,
    'voltage_imbalance': _IMBALANCE,
    'soc_imbalance': _IMBALANCE,
    'overcharge': {'hazard_type': 'overcharge', 'hazard_scope': 'pack', 'likelihood': 2, 'severity': 4, 'detectability': 2},
    'over_discharge': {'hazard_type': 'over_discharge', 'hazard_scope': 'pack', 'likelihood': 2, 'severity': 3, 'detectability': 2},
    'capacity_degradation': {'hazard_type': 'capacity_degradation', 'hazard_scope': 'pack', 'likelihood': 4, 'severity': 2, 'detectability': 3},
    'leakage': {'hazard_type': 'chemical_leakage', 'hazard_scope': 'pack', 'likelihood': 2, 'severity': 5, 'detectability': 3},
    'physical_damage': {'hazard_type': 'physical_damage', 'hazard_scope': 'module', 'likelihood': 2, 'severity': 4, 'detectability': 1},
    'insulation_failure': {'hazard_type': 'electrical_fault', 'hazard_scope': 'pack', 'likelihood': 2, 'severity': 5, 'detectability': 3},
}
