"""Rules for the external team and man-hours, shared by every place that can set them.

The resolve dialog, the wizard's Intervention step and the details popup all go through these,
so a ticket cannot end up with an external resolver but no external team, or external hours
with the team switched off.
"""
from decimal import Decimal, InvalidOperation

from vehicle.models.batteryInterventionLogs import BatteryInterventionLog, InterventionWorkLog

MAX_NAME = 150


def truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'on', 'yes')


def clean_team(log, involved, name, resolver_type):
    """Check the external-team switch, its name and the resolver type together.

    Returns ``(clean_name, errors)``. ``resolver_type`` may be blank (not recorded).
    """
    errors = {}
    name = (name or '').strip()
    if involved:
        if not name:
            errors['external_team_name'] = ['Enter the external team or company name.']
        elif len(name) > MAX_NAME:
            errors['external_team_name'] = [f'Keep the name under {MAX_NAME} characters.']
    else:
        name = ''
        if log is not None and log.pk and log.work_logs.filter(team=InterventionWorkLog.TEAM_EXTERNAL).exists():
            errors['external_team_involved'] = [
                'External man-hours are already recorded on this ticket. Delete those entries first.']

    if resolver_type and resolver_type not in dict(BatteryInterventionLog.RESOLVER_TYPE_CHOICES):
        errors['resolver_type'] = ['Choose Field Team or External Team.']
    elif resolver_type == BatteryInterventionLog.RESOLVER_EXTERNAL_TEAM and not involved:
        errors['resolver_type'] = ['No external team is on this ticket. Add the external team first.']
    return name, errors


def parse_hours(raw, required=True):
    """``(Decimal or None, error or None)``. Blank is fine when not required."""
    raw = (raw or '').strip()
    if not raw and not required:
        return None, None
    try:
        hours = Decimal(raw)
        if not hours.is_finite() or hours <= 0 or hours > InterventionWorkLog.MAX_HOURS:
            raise InvalidOperation
        return hours.quantize(Decimal('0.01')), None
    except (InvalidOperation, ValueError):
        return None, f'Enter the hours as a number above 0 and up to {InterventionWorkLog.MAX_HOURS}.'
