"""
Delete notifications older than N days (default 7), read or unread.
Usage: python manage.py cleanup_notifications [--days 7] [--dry-run]
Runs daily from dashboard/scheduler.py.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.models.notification import Notification

DEFAULT_RETENTION_DAYS = 7


class Command(BaseCommand):
    help = f"Delete notifications older than the given number of days (default: {DEFAULT_RETENTION_DAYS})"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=DEFAULT_RETENTION_DAYS,
                            help="Keep notifications newer than this many days")
        parser.add_argument("--dry-run", action="store_true",
                            help="Show what would be deleted without deleting")

    def handle(self, *args, **options):
        days = options["days"]
        if days < 1:
            self.stderr.write("--days must be at least 1")
            return
        cutoff = timezone.now() - timedelta(days=days)
        old = Notification.objects.filter(created_at__lt=cutoff)
        count = old.count()
        label = cutoff.strftime("%Y-%m-%d %H:%M:%S")
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING(f"[DRY RUN] Would delete {count} notification(s) older than {days} days (before {label})"))
            return
        old.delete()
        self.stdout.write(self.style.SUCCESS(f"Deleted {count} notification(s) older than {days} days (before {label})"))
