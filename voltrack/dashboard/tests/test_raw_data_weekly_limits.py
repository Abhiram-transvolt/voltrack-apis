"""
Per-user weekly request quotas for the Raw Data Dump page.

Design (see conversation): request-count limits, reset weekly (Monday 00:00
local time), three caps per feature -- "total" (both scopes combined),
"vehicle", "fleet". Site-wide defaults live in
dashboard.views.raw_data_dump.RAW_DATA_LIMITS; a user's UserProfile can
override any single one of the six fields (blank = inherit the default) --
no new model, just six nullable fields on the existing per-user profile
table plus counting the existing RawDataExport / RawLiveDataJob rows.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase
from django.utils import timezone

from dashboard.models import RawDataExport, RawLiveDataJob
from dashboard.views.raw_data_dump import (
    RAW_DATA_LIMITS,
    _effective_limit,
    _limit_response,
    _quota_snapshot,
    _week_start,
)


class EffectiveLimitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="limit-tester", password="x")

    def test_falls_back_to_site_default_when_no_override(self):
        self.assertEqual(
            _effective_limit(self.user, "export", "total"),
            RAW_DATA_LIMITS["export"]["total"],
        )

    def test_per_user_override_wins(self):
        self.user.profile.raw_export_max_total_per_week = 999
        self.user.profile.save()
        self.assertEqual(_effective_limit(self.user, "export", "total"), 999)

    def test_override_on_one_field_does_not_affect_others(self):
        self.user.profile.raw_export_max_fleet_per_week = 1
        self.user.profile.save()
        self.assertEqual(_effective_limit(self.user, "export", "fleet"), 1)
        self.assertEqual(
            _effective_limit(self.user, "export", "vehicle"),
            RAW_DATA_LIMITS["export"]["vehicle"],
        )
        self.assertEqual(
            _effective_limit(self.user, "live", "fleet"),
            RAW_DATA_LIMITS["live"]["fleet"],
        )


class WeekStartTests(TestCase):
    def test_monday_midnight_is_its_own_week_start(self):
        monday = timezone.make_aware(timezone.datetime(2026, 9, 14, 0, 0, 0))  # a Monday
        self.assertEqual(_week_start(monday), monday)

    def test_sunday_rolls_back_to_the_preceding_monday(self):
        sunday_evening = timezone.make_aware(timezone.datetime(2026, 9, 20, 23, 0, 0))
        expected_monday = timezone.make_aware(timezone.datetime(2026, 9, 14, 0, 0, 0))
        self.assertEqual(_week_start(sunday_evening), expected_monday)


class LimitResponseTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="quota-tester", password="x")

    def _make_export(self, *, scope, seconds_ago=0):
        export = RawDataExport.objects.create(
            user=self.user, scope=scope, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )
        if seconds_ago:
            RawDataExport.objects.filter(pk=export.pk).update(
                created_at=timezone.now() - timedelta(seconds=seconds_ago)
            )
        return export

    def test_under_both_caps_allows_request(self):
        self.assertIsNone(_limit_response(self.user, "export", "fleet"))

    def test_total_cap_blocks_regardless_of_scope_mix(self):
        self.user.profile.raw_export_max_total_per_week = 2
        self.user.profile.save()
        self._make_export(scope=RawDataExport.Scope.FLEET)
        self._make_export(scope=RawDataExport.Scope.VEHICLE)
        response = _limit_response(self.user, "export", "fleet")
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 429)

    def test_scope_cap_blocks_even_when_total_cap_not_reached(self):
        self.user.profile.raw_export_max_total_per_week = 100
        self.user.profile.raw_export_max_fleet_per_week = 1
        self.user.profile.save()
        self._make_export(scope=RawDataExport.Scope.FLEET)
        # Fleet cap (1) is hit; vehicle cap is untouched.
        self.assertIsNotNone(_limit_response(self.user, "export", "fleet"))
        self.assertIsNone(_limit_response(self.user, "export", "vehicle"))

    def test_requests_from_a_prior_week_do_not_count(self):
        self.user.profile.raw_export_max_total_per_week = 1
        self.user.profile.save()
        self._make_export(scope=RawDataExport.Scope.FLEET, seconds_ago=8 * 24 * 3600)
        self.assertIsNone(_limit_response(self.user, "export", "fleet"))

    def test_export_and_live_quotas_are_independent(self):
        self.user.profile.raw_export_max_total_per_week = 1
        self.user.profile.save()
        self._make_export(scope=RawDataExport.Scope.FLEET)
        self.assertIsNotNone(_limit_response(self.user, "export", "fleet"))
        self.assertIsNone(_limit_response(self.user, "live", "fleet"))

    def test_limit_response_payload_shape(self):
        self.user.profile.raw_export_max_total_per_week = 1
        self.user.profile.save()
        self._make_export(scope=RawDataExport.Scope.FLEET)
        response = _limit_response(self.user, "export", "fleet")
        import json
        payload = json.loads(response.content)
        self.assertFalse(payload["success"])
        self.assertTrue(payload["limit_reached"])
        # User-facing message stays plain -- no raw "X/Y" numbers, no mention
        # of "admin"; points the user at their supervisor instead.
        self.assertEqual(
            payload["errors"],
            [
                "Your weekly quota limit is over for this week. Contact "
                "your supervisor if this needs to be increased."
            ],
        )


class ViewIntegrationTests(TestCase):
    """The limit is enforced inside the real POST handlers, not just the helper."""

    def setUp(self):
        self.user = User.objects.create_user(username="quota-view-tester", password="x")
        self.factory = RequestFactory()

    @patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH")
    def test_export_start_returns_429_when_total_quota_exhausted(self, mock_spv):
        from dashboard.views.raw_data_dump import raw_data_export_start

        self.user.profile.raw_export_max_total_per_week = 0
        self.user.profile.save()

        request = self.factory.post(
            "/dashboard/raw-data-dump/export/start/",
            data={
                "scope": "fleet", "start_date": (timezone.localdate() - timedelta(days=1)).isoformat(), "end_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
                "location_columns": ["latitude"],
            },
        )
        request.user = self.user
        response = raw_data_export_start(request)

        import json
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 429)
        self.assertTrue(payload["limit_reached"])
        self.assertEqual(RawDataExport.objects.count(), 0)

    def test_live_start_returns_429_when_fleet_quota_exhausted(self):
        from dashboard.views.raw_data_dump import raw_live_data_start

        # Fleet-scope requests are admin-only (see _can_fleet_live) -- use a
        # superuser here so this test exercises the quota check, not that
        # gate.
        self.user.is_superuser = True
        self.user.save()
        self.user.profile.raw_live_max_fleet_per_week = 0
        self.user.profile.save()

        with patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH"):
            request = self.factory.post(
                "/dashboard/raw-data-dump/live/start/",
                data={"scope": "fleet"},
            )
            request.user = self.user
            response = raw_live_data_start(request)

        import json
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 429)
        self.assertTrue(payload["limit_reached"])
        self.assertEqual(RawLiveDataJob.objects.count(), 0)

    def test_live_start_rejects_unrecognized_scope_instead_of_skipping_quota(self):
        """
        Regression: an unrecognized ``scope`` value used to skip straight past
        the quota check (it only ran ``if scope in {FLEET, VEHICLE}``) and
        still reach job creation, bypassing the weekly quota entirely.
        """
        from dashboard.views.raw_data_dump import raw_live_data_start

        with patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH"):
            request = self.factory.post(
                "/dashboard/raw-data-dump/live/start/",
                data={"scope": "not-a-real-scope"},
            )
            request.user = self.user
            response = raw_live_data_start(request)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(RawLiveDataJob.objects.count(), 0)


class QuotaSnapshotTests(TestCase):
    """The 'current quota available' display: used/limit for all three kinds."""

    def setUp(self):
        self.user = User.objects.create_user(username="snapshot-tester", password="x")

    def test_shape_and_defaults_with_no_requests_yet(self):
        snapshot = _quota_snapshot(self.user, "export")
        self.assertEqual(
            snapshot,
            {
                "total": {"used": 0, "limit": RAW_DATA_LIMITS["export"]["total"]},
                "vehicle": {"used": 0, "limit": RAW_DATA_LIMITS["export"]["vehicle"]},
                "fleet": {"used": 0, "limit": RAW_DATA_LIMITS["export"]["fleet"]},
            },
        )

    def test_reflects_existing_requests_this_week(self):
        RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.FLEET, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )
        RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.VEHICLE, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )
        snapshot = _quota_snapshot(self.user, "export")
        self.assertEqual(snapshot["total"]["used"], 2)
        self.assertEqual(snapshot["fleet"]["used"], 1)
        self.assertEqual(snapshot["vehicle"]["used"], 1)

    def test_reflects_a_per_user_override(self):
        self.user.profile.raw_export_max_fleet_per_week = 42
        self.user.profile.save()
        self.assertEqual(_quota_snapshot(self.user, "export")["fleet"]["limit"], 42)


class RawDataQuotaEndpointTests(TestCase):
    """GET /raw-data-dump/quota/ -- the current logged-in user's usage/limits."""

    def setUp(self):
        self.user = User.objects.create_user(username="quota-endpoint-tester", password="x")
        self.factory = RequestFactory()

    def test_returns_both_features_for_the_current_user(self):
        from dashboard.views.raw_data_dump import raw_data_quota

        RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.FLEET, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )
        request = self.factory.get("/dashboard/raw-data-dump/quota/")
        request.user = self.user
        response = raw_data_quota(request)

        import json
        payload = json.loads(response.content)
        self.assertTrue(payload["success"])
        self.assertEqual(payload["export"]["total"]["used"], 1)
        self.assertEqual(payload["export"]["fleet"]["used"], 1)
        self.assertEqual(payload["live"]["total"]["used"], 0)

    def test_does_not_leak_another_users_usage(self):
        from dashboard.views.raw_data_dump import raw_data_quota

        other = User.objects.create_user(username="other-quota-user", password="x")
        RawDataExport.objects.create(
            user=other, scope=RawDataExport.Scope.FLEET, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )
        request = self.factory.get("/dashboard/raw-data-dump/quota/")
        request.user = self.user
        response = raw_data_quota(request)

        import json
        payload = json.loads(response.content)
        self.assertEqual(payload["export"]["total"]["used"], 0)


class QuotaPageContextTests(TestCase):
    """The page itself renders export_quota/live_quota on first load (no fetch needed)."""

    def setUp(self):
        self.user = User.objects.create_user(username="quota-page-tester", password="x")
        self.factory = RequestFactory()

    @patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH")
    def test_page_context_carries_both_quotas(self, mock_spv):
        from django.contrib.sessions.backends.db import SessionStore
        from django.test.signals import template_rendered

        from dashboard.views.raw_data_dump import raw_data_dump

        RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.FLEET, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )

        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "export_quota" in context:
                captured["export_quota"] = context["export_quota"]
                captured["live_quota"] = context["live_quota"]

        template_rendered.connect(on_render)
        try:
            request = self.factory.get("/dashboard/raw-data-dump/")
            request.user = self.user
            request.session = SessionStore()
            html = raw_data_dump(request).content.decode()
        finally:
            template_rendered.disconnect(on_render)

        self.assertEqual(captured["export_quota"]["total"]["used"], 1)
        self.assertEqual(captured["live_quota"]["total"]["used"], 0)
        # And it actually reaches the rendered page, not just the context.
        self.assertIn('id="rdd-quota-line"', html)
        self.assertIn('id="rdd-live-quota-line"', html)
