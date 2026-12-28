"""The acknowledgement, resolver-team and man-hour columns shared by every intervention export.

One place builds them, so the CSV, the Excel workbooks and the closed-ticket email always agree.
Callers should ``select_related('acknowledged_by')`` and ``prefetch_related('work_logs')`` so a
big export does not run a query per ticket.
"""
from django.utils import timezone

from vehicle.models.batteryInterventionLogs import work_hours_totals

HEADERS = [
    'Acknowledged By', 'Acknowledged At', 'Acknowledgement Note', 'Time to Acknowledge (hrs)',
    'Resolved By Team', 'External Team', 'Field Team Hours', 'External Team Hours', 'Total Man-hours',
]


def person_name(user):
    return (user.get_full_name() or user.get_username()) if user else ''


def acknowledged_at_text(log):
    return timezone.localtime(log.acknowledged_at).strftime('%Y-%m-%d %H:%M') if log.acknowledged_at else ''


def hours_to_acknowledge(log):
    """Hours from the ticket being created to its acknowledgement (blank if not acknowledged)."""
    if not log.acknowledged_at or not log.created_at:
        return ''
    return round(max((log.acknowledged_at - log.created_at).total_seconds(), 0) / 3600, 1)


def columns(log):
    """Values for ``HEADERS`` for one ticket. Hours are blank, not 0, when nothing was recorded."""
    totals = work_hours_totals(log)

    def hrs(key):
        return float(totals[key]) if totals[key] else ''

    return [
        person_name(log.acknowledged_by),
        acknowledged_at_text(log),
        log.acknowledgement_note or '',
        hours_to_acknowledge(log),
        log.get_resolver_type_display() if log.resolver_type else '',
        (log.external_team_name or 'Yes') if log.external_team_involved else '',
        hrs('field_team'), hrs('external_team'), hrs('total'),
    ]
