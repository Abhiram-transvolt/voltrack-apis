"""
Auto-close BatteryInterventionLog rows that have stayed 'Resolved' longer
than the configured InterventionAutoCloseRule window, without anyone
manually changing their status in the meantime.

Runs daily via the scheduler (see dashboard/scheduler.py). Can also be run
by hand:

    python manage.py close_stale_resolved_interventions
"""
import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionLog,
    InterventionAutoCloseRule,
)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Auto-close 'Resolved' battery intervention logs older than the configured rule window (after their effectiveness review date; never if marked Ineffective)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="List which logs would be auto-closed without changing anything.",
        )

    def handle(self, *args, **options):
        dry_run = options.get("dry_run", False)
        rule = InterventionAutoCloseRule.get_solo()

        if not rule.enabled:
            self.stdout.write("Auto-close rule is disabled — nothing to do.")
            return

        cutoff = timezone.now() - timedelta(days=rule.days)

        # resolved_at is only populated going forward from when this field was
        # introduced — fall back to updated_at for older rows that were
        # already 'resolved' before then.
        qs = BatteryInterventionLog.objects.filter(status='resolved').filter(
            Q(resolved_at__lte=cutoff) | Q(resolved_at__isnull=True, updated_at__lte=cutoff)
        )

        # Don't close a fix before its effectiveness review has had a chance to happen, and never
        # close one that has been found not to work (it needs a person, not a timer).
        today = timezone.localdate()
        qs = qs.exclude(effectiveness_check='ineffective').exclude(effectiveness_review_date__gt=today)

        if dry_run:
            for log in qs:
                self.stdout.write(f"[DRY RUN] Would auto-close {log.issue_id} ({log.vehicle_number})")
            self.stdout.write(
                self.style.WARNING(
                    f"Dry run: {qs.count()} log(s) would be moved Resolved -> Closed "
                    f"(threshold: {rule.days} day(s)). No changes made."
                )
            )
            return

        closed_count = 0
        for log in qs:
            try:
                log.status = 'closed'
                log.save()  # no `user` kwarg — this is a system-driven transition
                closed_count += 1
                self.stdout.write(f"Auto-closed {log.issue_id} ({log.vehicle_number})")
            except Exception as exc:
                logger.exception(
                    "Failed to auto-close intervention %s: %s", log.issue_id, exc
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Auto-close complete: {closed_count} log(s) moved Resolved -> Closed "
                f"(threshold: {rule.days} day(s))."
            )
        )
