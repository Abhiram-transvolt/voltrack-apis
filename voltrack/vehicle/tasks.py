from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from email_service.services.emailservice import cns_email_service
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog


@shared_task(bind=True)
def send_battery_intervention_due_date_reminder(self):
    """Send a daily reminder for battery intervention logs that are due today."""
    today = timezone.localdate()
    due_logs = BatteryInterventionLog.objects.filter(
        Q(reinspection_date=today) | Q(effectiveness_review_date=today)
    ).order_by('issue_reported_date')

    if not due_logs.exists():
        return {
            'success': True,
            'message': 'No battery intervention due-date reminders for today.',
            'count': 0,
        }

    result = cns_email_service.send_battery_intervention_due_date_alert(due_logs)
    result['count'] = due_logs.count()
    return result
