"""
Regression tests for two Raw Data Dump bugs reported by the user:

1. An intermittent "Job not found" error right after starting an export.
   Root cause: ``raw_data_service.run_export`` polled the status endpoint
   immediately after ``start_export`` returned, with zero tolerance for a
   transient 404 if the backend's job store is only eventually consistent
   with job creation. Fixed with a startup grace period that retries an
   early 404 instead of raising it as a fatal "job lost".

2. Nothing stopped a user from firing off back-to-back export requests.
   Fixed with a server-side cooldown in ``raw_data_export_start`` (the UI
   alone is bypassable by re-submitting the form directly).

3. A vehicle-scope export/live-data request wasn't checked against the
   active project, and the "Always included" mandatory-columns line was
   repeated once per dataset table on the 24 Hrs Live Data tab instead of
   shown once (both fixed below / in the view context).

4. The "Recent" tables (last N requests) should show only 5 on both tabs;
   the Export tab's table markup was missing from the page entirely even
   though the view/JS plumbing for it already existed.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase
from django.utils import timezone

from dashboard.models import RawDataExport, RawDataExportJob, RawLiveDataJob, Vehicle
from dashboard.services import raw_data_service as rds
from dashboard.views.raw_data_dump import EXPORT_COOLDOWN_SECONDS, _cooldown_response, _job_view


class RunExportStartupGraceTests(TestCase):
    """``run_export`` should tolerate a 404 shortly after the job starts."""

    def _params(self):
        return rds.ExportParams(
            vendor=next(iter(rds.VENDORS)),
            start_date=(timezone.localdate() - timedelta(days=1)).isoformat(),
            end_date=(timezone.localdate() - timedelta(days=1)).isoformat(),
        )

    def test_early_404_is_retried_not_raised(self):
        """
        A RawDataJobNotFound on the first poll (well within the grace period)
        must be swallowed and retried, not propagated.
        """
        calls = {"n": 0}

        def fake_get_status(dataset, job_id):
            calls["n"] += 1
            if calls["n"] < 3:
                raise rds.RawDataJobNotFound("job not found", status_code=404)
            return {"status": rds.TERMINAL_OK, "download_urls": []}

        sleeps = []
        with patch.object(rds, "get_export_status", side_effect=fake_get_status):
            result = rds.run_export(
                "location", self._params(), job_id="job-123",
                sleep=sleeps.append,
            )

        self.assertEqual(result["status"], rds.TERMINAL_OK)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(sleeps), 2)

    def test_404_past_grace_period_is_fatal(self):
        """A job still not found after the grace period is a real failure."""
        real_monotonic = rds.time.monotonic
        # Fast-forward the clock past STARTUP_GRACE_SECONDS on the 2nd check.
        clock = {"n": 0}

        def fake_monotonic():
            clock["n"] += 1
            base = real_monotonic()
            # First call establishes started_at/deadline; subsequent calls
            # jump forward past the grace period.
            return base + (0 if clock["n"] <= 2 else rds.STARTUP_GRACE_SECONDS + 5)

        def fake_get_status(dataset, job_id):
            raise rds.RawDataJobNotFound("job not found", status_code=404)

        with patch.object(rds, "get_export_status", side_effect=fake_get_status), \
             patch.object(rds.time, "monotonic", side_effect=fake_monotonic):
            with self.assertRaises(rds.RawDataJobNotFound):
                rds.run_export(
                    "location", self._params(), job_id="job-456",
                    sleep=lambda s: None,
                )

    def test_404_within_grace_but_past_a_short_total_timeout_is_a_timeout(self):
        """
        With a caller-supplied total_timeout shorter than STARTUP_GRACE_SECONDS,
        the job can hit the overall deadline while still inside the grace
        window. That's a real timeout, not "job not found" -- the except
        branch must raise RawDataExportTimeout, not re-raise RawDataJobNotFound.
        """
        def fake_get_status(dataset, job_id):
            raise rds.RawDataJobNotFound("job not found", status_code=404)

        with patch.object(rds, "get_export_status", side_effect=fake_get_status):
            with self.assertRaises(rds.RawDataExportTimeout):
                rds.run_export(
                    "location", self._params(), job_id="job-789",
                    total_timeout=1, poll_initial=5,
                    sleep=lambda s: None,
                )

    def test_success_on_first_poll_unaffected(self):
        """The common case (no 404 at all) is untouched by the new try/except."""
        def fake_get_status(dataset, job_id):
            return {"status": rds.TERMINAL_OK, "download_urls": []}

        with patch.object(rds, "get_export_status", side_effect=fake_get_status):
            result = rds.run_export(
                "location", self._params(), job_id="job-789",
                sleep=lambda s: None,
            )
        self.assertEqual(result["status"], rds.TERMINAL_OK)


class RecentListsCappedAtFiveTests(TestCase):
    """
    The "Recent exports" / "Recent live builds" tables should show only the
    last 5 requests, on both the initial page render and the polled refresh
    (``raw_data_export_status`` / ``raw_live_data_status`` with no id).
    """

    def setUp(self):
        self.user = User.objects.create_user(username="recent-list-tester", password="x")
        self.factory = RequestFactory()
        for _ in range(8):
            RawDataExport.objects.create(
                user=self.user, scope=RawDataExport.Scope.FLEET,
                vendor="dummy", spv="dummy",
                start_date=timezone.localdate(), end_date=timezone.localdate(),
                datasets=["location"],
            )
            RawLiveDataJob.objects.create(
                user=self.user, scope=RawLiveDataJob.Scope.FLEET, spv="DUMMYSPV",
                datasets=["points"], columns={"points": ["registration_number"]},
            )

    def test_export_page_context_capped_at_five(self):
        # Call the view directly (like the other tests here) rather than
        # through the Client/URL dispatch, so this doesn't also have to
        # satisfy the RBAC page-access middleware. Capture the render context
        # the same way Django's test Client does internally, via the
        # template_rendered signal.
        from django.contrib.sessions.backends.db import SessionStore
        from django.test.signals import template_rendered

        from dashboard.views.raw_data_dump import raw_data_dump

        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "recent_exports" in context:
                captured["recent_exports"] = list(context["recent_exports"])

        template_rendered.connect(on_render)
        try:
            request = self.factory.get("/dashboard/raw-data-dump/")
            request.user = self.user
            request.session = SessionStore()
            raw_data_dump(request)
        finally:
            template_rendered.disconnect(on_render)

        self.assertIn("recent_exports", captured)
        self.assertEqual(len(captured["recent_exports"]), 5)

    def test_export_status_polling_capped_at_five(self):
        from dashboard.views.raw_data_dump import raw_data_export_status

        request = self.factory.get("/dashboard/raw-data-dump/export/status/")
        request.user = self.user
        response = raw_data_export_status(request)
        import json
        payload = json.loads(response.content)
        self.assertEqual(len(payload["exports"]), 5)

    def test_live_status_polling_capped_at_five(self):
        from dashboard.views.raw_data_dump import raw_live_data_status

        request = self.factory.get("/dashboard/raw-data-dump/live/status/")
        request.user = self.user
        response = raw_live_data_status(request)
        import json
        payload = json.loads(response.content)
        self.assertEqual(len(payload["jobs"]), 5)


class RecentExportsTableMarkupTests(TestCase):
    """
    The Export tab's "Recent exports" table was missing from the HTML
    entirely -- the view computed ``recent_exports`` and the JS had a working
    loadRecent()/renderRecent() pair, but nothing in the markup gave them a
    #rdd-recent / #rdd-recent-body / #rdd-recent-empty to attach to.
    """

    def setUp(self):
        self.user = User.objects.create_user(username="recent-markup-tester", password="x")
        self.factory = RequestFactory()

    def test_recent_exports_table_ids_present(self):
        from django.contrib.sessions.backends.db import SessionStore

        from dashboard.views.raw_data_dump import raw_data_dump

        request = self.factory.get("/dashboard/raw-data-dump/")
        request.user = self.user
        request.session = SessionStore()
        html = raw_data_dump(request).content.decode()

        for element_id in ("rdd-recent", "rdd-recent-body", "rdd-recent-empty"):
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn("Recent exports", html)


class ExportCooldownTests(TestCase):
    """Server-side enforcement of the 2-minute gap between export requests."""

    def setUp(self):
        self.user = User.objects.create_user(username="cooldown-tester", password="x")

    def _make_export(self, *, seconds_ago: float):
        export = RawDataExport.objects.create(
            user=self.user,
            scope=RawDataExport.Scope.FLEET,
            vendor="dummy",
            spv="dummy",
            start_date=timezone.localdate(),
            end_date=timezone.localdate(),
            datasets=["location"],
        )
        RawDataExport.objects.filter(pk=export.pk).update(
            created_at=timezone.now() - timedelta(seconds=seconds_ago)
        )
        return export

    def test_no_prior_export_allows_request(self):
        self.assertIsNone(_cooldown_response(self.user, "export"))

    def test_recent_export_blocks_request(self):
        self._make_export(seconds_ago=5)
        response = _cooldown_response(self.user, "export")
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 429)
        import json
        payload = json.loads(response.content)
        self.assertFalse(payload["success"])
        self.assertTrue(payload["cooldown"])
        self.assertGreater(payload["retry_after_seconds"], 0)
        self.assertLessEqual(payload["retry_after_seconds"], EXPORT_COOLDOWN_SECONDS)

    def test_export_older_than_cooldown_allows_request(self):
        self._make_export(seconds_ago=EXPORT_COOLDOWN_SECONDS + 5)
        self.assertIsNone(_cooldown_response(self.user, "export"))

    def test_cooldown_is_per_user(self):
        self._make_export(seconds_ago=5)
        other = User.objects.create_user(username="other-user", password="x")
        self.assertIsNone(_cooldown_response(other, "export"))

    def test_export_start_view_returns_429_during_cooldown(self):
        self._make_export(seconds_ago=5)
        factory = RequestFactory()
        request = factory.post("/dashboard/raw-data-dump/export/start/", data={})
        request.user = self.user
        from dashboard.views.raw_data_dump import raw_data_export_start

        response = raw_data_export_start(request)
        self.assertEqual(response.status_code, 429)


class LiveCooldownTests(TestCase):
    """Same 2-minute cooldown as Export, applied independently to the 24 Hrs
    Live Data tab -- starting an export must not block a live build or vice
    versa, since each has its own cooldown clock server-side."""

    def setUp(self):
        self.user = User.objects.create_user(username="live-cooldown-tester", password="x")

    def _make_live_job(self, *, seconds_ago: float):
        job = RawLiveDataJob.objects.create(
            user=self.user, scope=RawLiveDataJob.Scope.FLEET, spv="DUMMYSPV",
            datasets=["points"], columns={"points": ["registration_number"]},
        )
        RawLiveDataJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timedelta(seconds=seconds_ago)
        )
        return job

    def test_no_prior_build_allows_request(self):
        self.assertIsNone(_cooldown_response(self.user, "live"))

    def test_recent_build_blocks_request(self):
        self._make_live_job(seconds_ago=5)
        response = _cooldown_response(self.user, "live")
        self.assertIsNotNone(response)
        self.assertEqual(response.status_code, 429)

    def test_build_older_than_cooldown_allows_request(self):
        self._make_live_job(seconds_ago=EXPORT_COOLDOWN_SECONDS + 5)
        self.assertIsNone(_cooldown_response(self.user, "live"))

    def test_recent_export_does_not_block_live_cooldown(self):
        RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.FLEET, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )
        # A brand-new export must not count against the live cooldown.
        self.assertIsNone(_cooldown_response(self.user, "live"))

    def test_recent_live_build_does_not_block_export_cooldown(self):
        self._make_live_job(seconds_ago=5)
        # A recent live build must not count against export's own cooldown.
        self.assertIsNone(_cooldown_response(self.user, "export"))

    def test_live_start_view_returns_429_during_cooldown(self):
        self._make_live_job(seconds_ago=5)
        factory = RequestFactory()
        request = factory.post("/dashboard/raw-data-dump/live/start/", data={"scope": "fleet"})
        request.user = self.user
        from dashboard.views.raw_data_dump import raw_live_data_start

        response = raw_live_data_start(request)
        self.assertEqual(response.status_code, 429)


class DownloadLinkExpiryViewTests(TestCase):
    """
    _job_view() must correctly surface whether an export job's presigned S3
    download URL has expired, so the frontend can show "Expired" instead of
    a link that looks clickable but won't reliably work.
    """

    def setUp(self):
        self.user = User.objects.create_user(username="expiry-tester", password="x")
        self.export = RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.FLEET, vendor="dummy", spv="dummy",
            start_date=timezone.localdate(), end_date=timezone.localdate(),
            datasets=["location"],
        )

    def _make_job(self, *, expires_in_seconds: float):
        job = RawDataExportJob.objects.create(
            export=self.export, dataset="location", vendor="dummy",
            status=RawDataExportJob.Status.SUCCEEDED,
            download_urls=[{"file": "export.csv", "size_mb": 1.2, "download_url": "https://example.com/x"}],
        )
        RawDataExportJob.objects.filter(pk=job.pk).update(
            urls_expire_at=timezone.now() + timedelta(seconds=expires_in_seconds)
        )
        job.refresh_from_db()
        return job

    def test_fresh_job_is_not_expired(self):
        job = self._make_job(expires_in_seconds=55 * 60)
        view = _job_view(job)
        self.assertFalse(view["urls_expired"])
        self.assertTrue(view["ready"])

    def test_old_job_is_expired(self):
        job = self._make_job(expires_in_seconds=-60)  # expired a minute ago
        view = _job_view(job)
        self.assertTrue(view["urls_expired"])
        # Still "ready" (it did succeed) -- the frontend uses urls_expired,
        # not ready, to decide whether to show a link or an "Expired" label.
        self.assertTrue(view["ready"])


class ExportVehicleProjectScopeTests(TestCase):
    """
    A registration number must belong to the currently active project. Before
    this fix, an export for a vehicle from a different (or nonexistent)
    project was still accepted and the job was enqueued.
    """

    def setUp(self):
        self.user = User.objects.create_user(username="veh-scope-tester", password="x")
        self.factory = RequestFactory()
        self.spv = next(iter(rds.SPVS)).upper()

    def _post(self, **fields):
        data = {
            "scope": "vehicle",
            "start_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
            "end_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
            "location_columns": ["latitude"],
        }
        data.update(fields)
        request = self.factory.post("/dashboard/raw-data-dump/export/start/", data=data)
        request.user = self.user
        return request

    @patch("dashboard.views.raw_data_dump._active_spv")
    def test_vehicle_not_in_project_is_rejected(self, mock_spv):
        mock_spv.return_value = self.spv
        from dashboard.views.raw_data_dump import raw_data_export_start

        request = self._post(registration_number="NOT-A-REAL-PLATE")
        response = raw_data_export_start(request)

        import json
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(payload["success"])
        self.assertTrue(
            any("not a vehicle in the currently selected project" in e for e in payload["errors"])
        )
        self.assertEqual(RawDataExport.objects.count(), 0)

    @patch("dashboard.views.raw_data_dump._active_spv")
    def test_vehicle_in_a_different_project_is_rejected(self, mock_spv):
        mock_spv.return_value = self.spv
        Vehicle.objects.create(registration_number="MH12AB1234", project_name="SOME-OTHER-PROJECT")
        from dashboard.views.raw_data_dump import raw_data_export_start

        request = self._post(registration_number="MH12AB1234")
        response = raw_data_export_start(request)

        import json
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 400)
        self.assertTrue(
            any("not a vehicle in the currently selected project" in e for e in payload["errors"])
        )
        self.assertEqual(RawDataExport.objects.count(), 0)

    @patch("dashboard.tasks.enqueue_raw_data_export", return_value=None)
    @patch("dashboard.views.raw_data_dump._active_spv")
    def test_vehicle_in_the_active_project_passes_the_check(self, mock_spv, mock_enqueue):
        # Stub out the task enqueue so a request that clears the vehicle check
        # doesn't go on to spin up a real background thread hitting the
        # (unconfigured, in tests) external export API.
        mock_spv.return_value = self.spv
        Vehicle.objects.create(registration_number="MH12AB1234", project_name=self.spv)
        from dashboard.views.raw_data_dump import raw_data_export_start

        request = self._post(registration_number="mh12ab1234")  # lower-case on purpose
        response = raw_data_export_start(request)

        import json
        payload = json.loads(response.content)
        if response.status_code == 400:
            self.assertFalse(
                any("not a vehicle in the currently selected project" in e for e in payload["errors"]),
                f"unexpected rejection: {payload['errors']}",
            )

    @patch("dashboard.views.raw_data_dump._active_spv")
    def test_fleet_scope_skips_the_vehicle_check_entirely(self, mock_spv):
        mock_spv.return_value = self.spv
        from dashboard.views.raw_data_dump import raw_data_export_start

        # Fleet scope, unlike the earlier vehicle-scope tests, can clear every
        # other validation too and reach real job creation — stub the enqueue
        # so this stays hermetic (no real thread hitting the external API).
        with patch("dashboard.tasks.enqueue_raw_data_export", return_value=None):
            request = self._post(scope="fleet", registration_number="")
            response = raw_data_export_start(request)

        import json
        payload = json.loads(response.content)
        if response.status_code == 400:
            self.assertFalse(
                any("not a vehicle in the currently selected project" in e for e in payload["errors"])
            )


class LiveDataVehicleProjectScopeTests(TestCase):
    """Same project-scope guard, for the comma-separated 24 Hrs Live Data form."""

    def setUp(self):
        self.user = User.objects.create_user(username="live-veh-scope-tester", password="x")
        self.factory = RequestFactory()
        self.spv = "DUMMYSPV"

    @patch("dashboard.views.raw_data_dump._active_spv")
    def test_unknown_vehicle_in_comma_list_is_rejected(self, mock_spv):
        mock_spv.return_value = self.spv
        Vehicle.objects.create(registration_number="MH12AB1234", project_name=self.spv)
        from dashboard.views.raw_data_dump import raw_live_data_start

        request = self.factory.post(
            "/dashboard/raw-data-dump/live/start/",
            data={"scope": "vehicle", "registration_number": "MH12AB1234, NOT-REAL-PLATE"},
        )
        request.user = self.user
        response = raw_live_data_start(request)

        import json
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(payload["success"])
        self.assertTrue(any("NOT-REAL-PLATE" in e for e in payload["errors"]))


class LiveDataVehicleCountCapTests(TestCase):
    """24 Hrs Live Data: at most LIVE_MAX_VEHICLES_PER_REQUEST vehicles per request."""

    def setUp(self):
        self.user = User.objects.create_user(username="live-veh-cap-tester", password="x")
        self.factory = RequestFactory()
        self.spv = "DUMMYSPV"
        for i in range(5):
            Vehicle.objects.create(registration_number=f"MH12AB000{i}", project_name=self.spv)

    def _post(self, reg_numbers):
        from dashboard.views.raw_data_dump import raw_live_data_start

        request = self.factory.post(
            "/dashboard/raw-data-dump/live/start/",
            data={"scope": "vehicle", "registration_number": ", ".join(reg_numbers)},
        )
        request.user = self.user
        with patch("dashboard.views.raw_data_dump._active_spv", return_value=self.spv):
            return raw_live_data_start(request)

    def test_over_the_cap_is_rejected(self):
        from dashboard.views.raw_data_dump import LIVE_MAX_VEHICLES_PER_REQUEST

        reg_numbers = [f"MH12AB000{i}" for i in range(LIVE_MAX_VEHICLES_PER_REQUEST + 1)]
        response = self._post(reg_numbers)

        import json
        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(payload["success"])
        self.assertTrue(any(str(LIVE_MAX_VEHICLES_PER_REQUEST) in e for e in payload["errors"]))
        self.assertEqual(RawLiveDataJob.objects.count(), 0)

    def test_exactly_at_the_cap_is_allowed(self):
        from dashboard.views.raw_data_dump import LIVE_MAX_VEHICLES_PER_REQUEST

        reg_numbers = [f"MH12AB000{i}" for i in range(LIVE_MAX_VEHICLES_PER_REQUEST)]
        response = self._post(reg_numbers)

        import json
        payload = json.loads(response.content)
        # May still fail later (e.g. no columns picked in this minimal POST),
        # but must not be rejected for the vehicle count specifically.
        if response.status_code == 400:
            self.assertFalse(
                any("up to" in e and "vehicles at a time" in e for e in payload["errors"])
            )


class LiveDataMandatoryColumnsShownOnceTests(TestCase):
    """
    "Always included: registration_number, gps_time, spv" was rendered once
    under the Geolocation table AND once under the BMS table on the 24 Hrs
    Live Data tab (both datasets share the same mandatory columns) — should
    appear exactly once, above both tables, matching the Export tab.
    """

    def setUp(self):
        self.user = User.objects.create_user(username="live-cols-tester", password="x")
        self.factory = RequestFactory()

    @patch("dashboard.views.raw_data_dump._active_spv", return_value="ULTRATECH")
    def test_always_included_line_appears_once(self, mock_spv):
        from django.contrib.sessions.backends.db import SessionStore

        from dashboard.views.raw_data_dump import raw_data_dump

        request = self.factory.get("/dashboard/raw-data-dump/")
        request.user = self.user
        request.session = SessionStore()
        response = raw_data_dump(request)
        html = response.content.decode()

        self.assertEqual(html.count("Always included:"), 2)  # Export tab + Live tab, one each
        # Exact tag match (">GPS Time<") - a bare substring search would also
        # match the unrelated "GPS Time OBD" column and give a false pass.
        for col in ("Registration Number", "GPS Time", "SPV"):
            needle = ">" + col + "<"
            self.assertEqual(
                html.count(needle), 2,
                f"expected '{col}' to appear exactly twice (mandatory-columns list x2 "
                f"tabs), found {html.count(needle)} - likely duplicated per live dataset table",
            )
