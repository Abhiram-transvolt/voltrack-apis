"""
Regression tests for two 24 Hrs Live Data bugs:

1. The custom time-range picker is labelled "(IST)" and sends a naive
   ``datetime-local`` value (no UTC offset) -- e.g. "2026-09-29T10:28" means
   10:28 IST. ``raw_live_data_service.to_twins_ts`` used to treat that string
   as if it were already UTC, so a value the user picked well inside the last
   24 hours could land outside the server's UTC-computed window and get
   rejected with "Custom range must be within the last 24 hours." Fixed by
   interpreting the form's naive value as IST before converting to UTC.

2. Whole-fleet 24 Hrs Live Data pulls (every vehicle, every dataset) are now
   admin-only (``is_staff``); everyone else is limited to vehicle-scope
   requests of up to ``LIVE_MAX_VEHICLES_PER_REQUEST`` plates.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

from dashboard.models import RawLiveDataJob
from dashboard.services import raw_live_data_service as rls

IST = ZoneInfo("Asia/Kolkata")


class ToTwinsTsISTTests(TestCase):
    def test_naive_value_is_left_as_is_by_default(self):
        # Internal callers (default_window) pass already-UTC values -- no
        # shift should happen unless assume_ist is explicitly requested.
        result = rls.to_twins_ts("2026-01-01T00:00:00")
        self.assertEqual(result, "2026-01-01T00:00:00Z")

    def test_naive_value_is_shifted_from_ist_to_utc_when_requested(self):
        # 2026-01-01 10:00 IST == 2026-01-01 04:30 UTC.
        result = rls.to_twins_ts("2026-01-01T10:00", assume_ist=True)
        self.assertEqual(result, "2026-01-01T04:30:00Z")

    def test_an_ist_wall_clock_pick_within_the_last_24h_stays_within_window(self):
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        now_ist = now_utc.replace(tzinfo=timezone.utc).astimezone(IST).replace(tzinfo=None)

        # A pick 2 hours ago on the user's own (IST) clock.
        picked_ist = now_ist - timedelta(hours=2)
        picked_str = picked_ist.strftime("%Y-%m-%dT%H:%M")

        converted = rls.to_twins_ts(picked_str, assume_ist=True)
        window_start, window_end = rls.default_window(tolerance_minutes=5)

        self.assertGreaterEqual(converted, window_start)
        self.assertLessEqual(converted, window_end)


class LiveFleetAdminGateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="live-fleet-tester", password="x")
        self.factory = RequestFactory()

    def _post_fleet(self, *, with_columns=False):
        from dashboard.views.raw_data_dump import raw_live_data_start

        data = {"scope": "fleet"}
        if with_columns:
            data["points_columns"] = ["speed"]
        request = self.factory.post(
            "/dashboard/raw-data-dump/live/start/", data=data,
        )
        request.user = self.user
        with patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH"):
            return raw_live_data_start(request)

    def test_non_admin_cannot_start_a_fleet_wide_live_build(self):
        response = self._post_fleet()
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(payload["success"])
        self.assertEqual(RawLiveDataJob.objects.count(), 0)

    def test_admin_can_start_a_fleet_wide_live_build(self):
        self.user.is_superuser = True
        self.user.save()

        with patch("dashboard.tasks.enqueue_raw_live_export", return_value=None):
            response = self._post_fleet(with_columns=True)

        payload = json.loads(response.content)
        self.assertNotEqual(response.status_code, 403, f"admin was blocked: {payload}")
        self.assertEqual(RawLiveDataJob.objects.count(), 1)
        self.assertEqual(RawLiveDataJob.objects.get().scope, "fleet")

    def test_django_admin_staff_user_can_start_a_fleet_wide_live_build(self):
        self.user.is_staff = True
        self.user.save()

        with patch("dashboard.tasks.enqueue_raw_live_export", return_value=None):
            response = self._post_fleet(with_columns=True)

        self.assertNotEqual(response.status_code, 403, "a user with Django admin access was blocked")
        self.assertEqual(RawLiveDataJob.objects.count(), 1)

    def test_page_context_flags_fleet_access_by_superuser_status(self):
        from django.contrib.sessions.backends.db import SessionStore
        from django.test.signals import template_rendered

        from dashboard.views.raw_data_dump import raw_data_dump

        request = self.factory.get("/dashboard/raw-data-dump/")
        request.user = self.user
        request.session = SessionStore()

        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "can_fleet_live" in context:
                captured["can_fleet_live"] = context["can_fleet_live"]

        template_rendered.connect(on_render)
        try:
            with patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH"):
                raw_data_dump(request)
        finally:
            template_rendered.disconnect(on_render)

        self.assertFalse(captured["can_fleet_live"])

        self.user.is_superuser = True
        self.user.save()
        template_rendered.connect(on_render)
        try:
            with patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH"):
                raw_data_dump(request)
        finally:
            template_rendered.disconnect(on_render)
        self.assertTrue(captured["can_fleet_live"])

    def test_live_max_vehicles_is_five(self):
        from dashboard.views.raw_data_dump import LIVE_MAX_VEHICLES_PER_REQUEST

        self.assertEqual(LIVE_MAX_VEHICLES_PER_REQUEST, 5)
