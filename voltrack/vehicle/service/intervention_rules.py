"""
Business rules shared by the battery intervention form, its suggestions API and the
overdue digest: what counts as the same alarm, how far back to look, and how many
times an issue has recurred.
"""
from datetime import date

from dateutil.relativedelta import relativedelta
from django.db.models import Value
from django.db.models.functions import Lower, Replace, Upper

from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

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


def with_alarm_key(qs):
    """Annotate ``_alarm_key`` so alarms can be compared ignoring case and spaces."""
    return qs.annotate(_alarm_key=Lower(Replace('alarm_type', Value(' '), Value('_'))))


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


def overdue_logs(today=None):
    """Logs past their target closure date that are not yet resolved or closed."""
    today = today or date.today()
    return BatteryInterventionLog.objects.filter(
        target_closure_date__lt=today,
    ).exclude(
        status__in=BatteryInterventionLog.RESOLUTION_STATUSES,
    ).order_by('target_closure_date', 'issue_reported_date')
