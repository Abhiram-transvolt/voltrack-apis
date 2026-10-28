"""
Regression tests: any backend/API failure while running a Raw Data Dump job
(timeout, 5xx, connection drop, unexpected exception, ...) must show the
user a generic, friendly message -- never the raw exception text, which can
contain internal API URLs, HTTP status/detail payloads, or a Python
traceback fragment. The real exception is still logged server-side (not
asserted here beyond "doesn't crash"); only the user-facing ``.error``
field is checked.
"""

from __future__ import annotations

from unittest.mock import patch

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from dashboard.models import RawDataExport, RawDataExportJob, RawLiveDataJob
from dashboard.services import raw_data_service as rds
from dashboard.services import raw_live_data_service as rls
from dashboard.tasks import JOB_FRIENDLY_ERROR, _run_one_job, run_raw_live_export


class RunOneJobFriendlyErrorTests(TestCase):
    """dashboard.tasks._run_one_job (the Export/90-days job runner)."""

    def setUp(self):
        self.user = User.objects.create_user(username="friendly-error-tester", password="x")
        self.export = RawDataExport.objects.create(
            user=self.user, scope=RawDataExport.Scope.FLEET, vendor="eka", spv="ultratech",
            # Exports only cover up to yesterday (rds.ExportParams.validate rejects today).
            start_date=timezone.now().date() - timedelta(days=1),
            end_date=timezone.now().date() - timedelta(days=1),
            datasets=["location"],
        )
        self.job = RawDataExportJob.objects.create(
            export=self.export, dataset="location", vendor="eka",
            columns=["registration_number"],
        )

    def _run_with(self, *, start_side_effect=None, run_export_side_effect=None):
        with patch.object(rds, "start_export", side_effect=start_side_effect) if start_side_effect else patch.object(
            rds, "start_export", return_value={"job_id": "job-1", "status": "RUNNING"}
        ):
            with patch.object(rds, "run_export", side_effect=run_export_side_effect):
                _run_one_job(self.export, self.job)
        self.job.refresh_from_db()

    def test_api_error_shows_friendly_message(self):
        self._run_with(run_export_side_effect=rds.RawDataAPIError(
            "POST https://internal-api.example.com/raw-data/location/export -> HTTP 500: "
            "{'detail': 'Traceback (most recent call last): ...'}"
        ))
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawDataExportJob.Status.FAILED)

    def test_timeout_shows_friendly_message(self):
        self._run_with(run_export_side_effect=rds.RawDataExportTimeout(
            "raw-data location export job_id=abc123 still RUNNING after 900s",
            job_id="abc123", last_status="RUNNING",
        ))
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawDataExportJob.Status.TIMEOUT)

    def test_job_not_found_shows_friendly_message(self):
        self._run_with(run_export_side_effect=rds.RawDataJobNotFound(
            "job not found (backend restarted or job expired) — re-submit", status_code=404,
        ))
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawDataExportJob.Status.LOST)

    def test_export_failed_shows_friendly_message(self):
        self._run_with(run_export_side_effect=rds.RawDataExportFailed(
            "raw-data location export FAILED: internal backend stack trace here",
            status="FAILED", reason="internal backend stack trace here", job_id="job-1",
        ))
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawDataExportJob.Status.FAILED)

    def test_unexpected_exception_shows_friendly_message(self):
        self._run_with(run_export_side_effect=ValueError("division by zero at line 42 in some_internal_module.py"))
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawDataExportJob.Status.FAILED)

    def test_invalid_params_shows_friendly_message(self):
        with patch.object(rds.ExportParams, "validate", side_effect=rds.RawDataValidationError("spv must be one of [...]")):
            _run_one_job(self.export, self.job)
        self.job.refresh_from_db()
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawDataExportJob.Status.FAILED)


class RunRawLiveExportFriendlyErrorTests(TestCase):
    """dashboard.tasks.run_raw_live_export (the 24 Hrs Live Data job runner)."""

    def setUp(self):
        self.user = User.objects.create_user(username="live-friendly-error-tester", password="x")
        self.job = RawLiveDataJob.objects.create(
            user=self.user, scope=RawLiveDataJob.Scope.FLEET, spv="ULTRATECH",
            datasets=["points"], columns={"points": ["registration_number"]},
        )

    def test_twins_api_failure_shows_friendly_message(self):
        with patch.object(rls, "vendor_for", return_value="eka"), \
             patch.object(rls, "fetch_live_points", side_effect=rls.RawLiveDataError(
                 "TWINS points request failed: ConnectTimeout(...) at https://twins.internal/fetch_points"
             )):
            run_raw_live_export.run(self.job.id)
        self.job.refresh_from_db()
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawLiveDataJob.Status.FAILED)

    def test_unexpected_exception_shows_friendly_message(self):
        with patch.object(rls, "vendor_for", side_effect=RuntimeError("boom: internal stack detail")):
            run_raw_live_export.run(self.job.id)
        self.job.refresh_from_db()
        self.assertEqual(self.job.error, JOB_FRIENDLY_ERROR)
        self.assertEqual(self.job.status, RawLiveDataJob.Status.FAILED)
