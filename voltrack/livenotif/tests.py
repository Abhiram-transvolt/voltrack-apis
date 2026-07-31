from datetime import datetime, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, RequestFactory
from django.utils import timezone

from . import utils as livenotif
from .models import Event, EventType
from .views import get_active_toasts


class StaleAlertRegressionTests(TestCase):
    """
    Regression tests for the "stale alerts shown as live" bug.

    Root cause: alerts were always timestamped with processing time
    (datetime.now()) instead of their real trigger time, so a
    backlogged/redelivered message would look brand new no matter how
    old the underlying event actually was. See ALERT_SAFEGUARDS.md
    section 5 for the fix this guards against regressing.
    """

    def setUp(self):
        self.user = User.objects.create_user(username="tester", password="pw")

    def test_fresh_alert_is_active_and_created_now(self):
        now = datetime.now()
        event = livenotif.medium("EVT-TEST-FRESH", "T1 | Test Event | Time: now", now.isoformat())

        self.assertTrue(event.is_active)
        self.assertLess(
            abs((timezone.localtime(event.created_at).replace(tzinfo=None) - now).total_seconds()),
            5,
        )

    def test_stale_alert_is_created_inactive(self):
        old_time = datetime.now() - timedelta(days=13)
        event = livenotif.medium(
            "EVT-TEST-STALE", "T1 | Test Event | Time: old", old_time.isoformat()
        )

        # Stale alerts must never come back as "active" (live), even though
        # they're still recorded for history/audit.
        self.assertFalse(event.is_active)

        # created_at must reflect the real trigger time, not processing time.
        stored = Event.objects.get(pk=event.pk)
        self.assertLess(
            abs((timezone.localtime(stored.created_at).replace(tzinfo=None) - old_time).total_seconds()),
            5,
        )

    def test_active_toasts_endpoint_excludes_old_events_even_if_active(self):
        """
        Defense-in-depth: even if some future code path creates an Event
        with is_active=True but an old created_at, the toast API must not
        serve it as live.
        """
        event_type = EventType.objects.create(
            event_id="EVT-TEST-BYPASS",
            event_name="Bypass Test",
            event_description="T1 | Bypass | Time: old",
            severity="medium",
        )
        old_event = Event.objects.create(event_type=event_type, is_active=True)
        Event.objects.filter(pk=old_event.pk).update(
            created_at=timezone.now() - timedelta(days=13)
        )

        # Call the view directly (bypassing project/RBAC middleware, which
        # isn't relevant to this endpoint's own filtering logic).
        request = RequestFactory().get("/livenotif/api/toasts/")
        request.user = self.user
        response = get_active_toasts(request)

        self.assertEqual(response.status_code, 200)
        returned_ids = [t["id"] for t in response.json()["toasts"]]
        self.assertNotIn(old_event.id, returned_ids)
