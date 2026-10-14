from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from email_service.services.emailservice import cns_email_service
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog


class Command(BaseCommand):
    help = "Send daily battery intervention due-date reminder email."

    def handle(self, *args, **options):
        today = timezone.localdate()
        due_logs = BatteryInterventionLog.objects.filter(
            Q(reinspection_date=today)
            | Q(effectiveness_review_date=today)
            | Q(review_date_30=today)
            | Q(review_date_60=today)
        ).order_by('issue_reported_date')

        if not due_logs.exists():
            self.stdout.write(self.style.SUCCESS("No battery intervention due-date reminders for today."))
            return

        result = cns_email_service.send_battery_intervention_due_date_alert(due_logs)
        if result.get('success'):
            self.stdout.write(
                self.style.SUCCESS(
                    f"Battery intervention due-date reminder email sent for {due_logs.count()} issue(s)."
                )
            )
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"Failed to send battery intervention due-date reminder: {result.get('error', 'Unknown error')}"
                )
            )
