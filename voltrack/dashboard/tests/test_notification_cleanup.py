from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from dashboard.models import Notification


class NotificationCleanupTests(TestCase):
    def setUp(self):
        self.u1 = User.objects.create_user("n1", password="x")
        self.u2 = User.objects.create_user("n2", password="x")

    def _make(self, user, days_old, title, read=False):
        n = Notification.objects.create(user=user, title=title, message="m", is_read=read)
        Notification.objects.filter(pk=n.pk).update(created_at=timezone.now() - timedelta(days=days_old, hours=1))
        return n

    def test_deletes_only_notifications_older_than_seven_days_for_every_user(self):
        old_unread = self._make(self.u1, 8, "old unread")
        old_read = self._make(self.u2, 30, "old read", read=True)
        fresh = self._make(self.u1, 6, "fresh")
        today = self._make(self.u2, 0, "today")

        call_command("cleanup_notifications", stdout=StringIO())

        self.assertFalse(Notification.objects.filter(pk__in=[old_unread.pk, old_read.pk]).exists())
        self.assertEqual(set(Notification.objects.values_list("pk", flat=True)), {fresh.pk, today.pk})

    def test_dry_run_deletes_nothing(self):
        self._make(self.u1, 10, "old")
        call_command("cleanup_notifications", "--dry-run", stdout=StringIO())
        self.assertEqual(Notification.objects.count(), 1)

    def test_days_option(self):
        self._make(self.u1, 3, "three days")
        call_command("cleanup_notifications", days=2, stdout=StringIO())
        self.assertEqual(Notification.objects.count(), 0)
