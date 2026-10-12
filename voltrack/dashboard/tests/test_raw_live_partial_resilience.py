"""
Regression tests: a transient failure on ONE dataset (e.g. TWINS times out on
BMS) used to discard the OTHER dataset's already-fetched data and fail the
whole 24 Hrs Live Data job. Now each dataset is fetched independently: the
job is marked PARTIAL (not FAILED) and the .xlsx still gets built from
whatever succeeded, with a friendly note about what's missing.
"""

from __future__ import annotations

from unittest.mock import Mock, patch

import requests
from django.contrib.auth.models import User
from django.core.files.storage import default_storage
from django.test import TestCase

from dashboard.models import RawLiveDataJob
from dashboard.services import raw_live_data_service as rls
from dashboard.tasks import run_raw_live_export


class LiveDataPartialResilienceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="partial-live-tester", password="x")
        self.job = RawLiveDataJob.objects.create(
            user=self.user, scope=RawLiveDataJob.Scope.FLEET, spv="ULTRATECH",
            datasets=["points", "obd"],
            columns={"points": ["registration_number"], "obd": ["registration_number"]},
        )

    def _fetch_side_effect(self, *, fails=()):
        def _fake(dataset, **kwargs):
            if dataset in fails:
                raise rls.RawLiveDataError(f"TWINS {dataset} request failed: simulated timeout")
            return [{"registration_number": "MH12AB1234"}], {"truncated": False}
        return _fake

    def test_one_dataset_failing_still_produces_a_file_with_the_other(self):
        with patch.object(rls, "vendor_for", return_value="intangles"), \
             patch.object(rls, "fetch_live_points", side_effect=self._fetch_side_effect(fails={"obd"})), \
             patch.object(default_storage, "save", return_value="fake/path.xlsx"):
            run_raw_live_export.run(self.job.id)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, RawLiveDataJob.Status.PARTIAL)
        self.assertTrue(self.job.ready)  # a file DID get built
        self.assertIn("BMS", self.job.error)
        self.assertIn("Geolocation", self.job.error)
        self.assertGreater(self.job.row_count, 0)

    def test_dataset_with_a_clean_but_empty_response_is_flagged_partial(self):
        """
        Regression: TWINS can return 200 OK with zero rows for one dataset
        (e.g. a BMS unit hasn't reported in the requested window) while the
        other dataset has real data. That's not a RawLiveDataError, so it
        used to sail through as a plain SUCCEEDED job with a silently empty
        sheet -- the user saw "Succeeded" but the BMS tab had no data and no
        explanation why.
        """
        def _fake(dataset, **kwargs):
            if dataset == "obd":
                return [], {"truncated": False}
            return [{"registration_number": "MH12AB1234"}], {"truncated": False}

        with patch.object(rls, "vendor_for", return_value="intangles"), \
             patch.object(rls, "fetch_live_points", side_effect=_fake), \
             patch.object(default_storage, "save", return_value="fake/path.xlsx"):
            run_raw_live_export.run(self.job.id)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, RawLiveDataJob.Status.PARTIAL)
        self.assertTrue(self.job.ready)
        self.assertIn("BMS", self.job.error)
        self.assertIn("no data", self.job.error)
        self.assertGreater(self.job.row_count, 0)  # Geolocation still has rows

    def test_both_datasets_are_fetched_and_land_in_their_own_sheet(self):
        """
        Regression: both Geolocation and BMS must actually be fetched (the
        datasets now run concurrently in a thread pool rather than one after
        another) and each ends up as real rows in its own sheet of the
        built .xlsx -- not just present in job.datasets.
        """
        calls = []

        def _fake(dataset, **kwargs):
            calls.append(dataset)
            if dataset == "obd":
                return [{"registration_number": "MH12AB1234", "a_max_cell_volt": "55"}], {"truncated": False}
            return [{"registration_number": "MH12AB1234", "latitude": "18.5"}], {"truncated": False}

        saved_xlsx = {}

        def _fake_save(path, content):
            saved_xlsx["bytes"] = content.read()
            return "fake/path.xlsx"

        with patch.object(rls, "vendor_for", return_value="intangles"), \
             patch.object(rls, "fetch_live_points", side_effect=_fake), \
             patch.object(default_storage, "save", side_effect=_fake_save):
            run_raw_live_export.run(self.job.id)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, RawLiveDataJob.Status.SUCCEEDED)
        self.assertCountEqual(calls, ["points", "obd"])

        from io import BytesIO
        from openpyxl import load_workbook

        wb = load_workbook(BytesIO(saved_xlsx["bytes"]))
        self.assertEqual(set(wb.sheetnames), {"Geolocation", "BMS"})
        geo_rows = list(wb["Geolocation"].iter_rows(values_only=True))
        bms_rows = list(wb["BMS"].iter_rows(values_only=True))
        self.assertEqual(len(geo_rows), 2)  # header + 1 data row
        self.assertEqual(len(bms_rows), 2)

    def test_all_datasets_failing_is_a_real_failure(self):
        with patch.object(rls, "vendor_for", return_value="intangles"), \
             patch.object(rls, "fetch_live_points", side_effect=self._fetch_side_effect(fails={"points", "obd"})):
            run_raw_live_export.run(self.job.id)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, RawLiveDataJob.Status.FAILED)
        self.assertFalse(self.job.ready)
        # Friendly message only -- no raw exception text.
        self.assertNotIn("simulated timeout", self.job.error)

    def test_both_datasets_succeeding_is_a_full_success(self):
        with patch.object(rls, "vendor_for", return_value="intangles"), \
             patch.object(rls, "fetch_live_points", side_effect=self._fetch_side_effect()), \
             patch.object(default_storage, "save", return_value="fake/path.xlsx"):
            run_raw_live_export.run(self.job.id)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, RawLiveDataJob.Status.SUCCEEDED)
        self.assertTrue(self.job.ready)
        self.assertEqual(self.job.error, "")


class RawLiveDataJobModelTests(TestCase):
    """PARTIAL must behave like a terminal, downloadable state everywhere the
    model exposes status semantics -- these are the properties the frontend
    and the polling endpoints rely on."""

    def setUp(self):
        self.user = User.objects.create_user(username="partial-model-tester", password="x")

    def test_partial_is_terminal(self):
        job = RawLiveDataJob.objects.create(
            user=self.user, spv="ULTRATECH", status=RawLiveDataJob.Status.PARTIAL,
        )
        self.assertTrue(job.is_terminal)

    def test_partial_with_file_is_ready(self):
        job = RawLiveDataJob.objects.create(
            user=self.user, spv="ULTRATECH", status=RawLiveDataJob.Status.PARTIAL,
            file_path="raw_live_exports/1/1.xlsx",
        )
        self.assertTrue(job.ready)

    def test_partial_without_file_is_not_ready(self):
        job = RawLiveDataJob.objects.create(
            user=self.user, spv="ULTRATECH", status=RawLiveDataJob.Status.PARTIAL,
        )
        self.assertFalse(job.ready)


class PageRetryTests(TestCase):
    """A single TWINS page request now retries on a transient failure
    instead of immediately failing the whole (possibly multi-page) pull."""

    def _response(self, payload):
        resp = Mock()
        resp.raise_for_status = Mock()
        resp.json.return_value = payload
        return resp

    def test_succeeds_after_a_transient_failure(self):
        sleeps = []
        with patch.object(
            rls.requests, "get",
            side_effect=[
                requests.exceptions.ConnectTimeout("timed out"),
                self._response({"vehicles": {}, "has_more": False}),
            ],
        ):
            payload = rls._get_page_with_retries(
                "https://twins.example/fetch_points", {}, {}, "points", sleep=sleeps.append
            )
        self.assertEqual(payload, {"vehicles": {}, "has_more": False})
        self.assertEqual(len(sleeps), 1)  # one retry wait, then success

    def test_raises_friendly_wrapped_error_after_exhausting_retries(self):
        with patch.object(
            rls.requests, "get",
            side_effect=requests.exceptions.ConnectTimeout("still down"),
        ):
            with self.assertRaises(rls.RawLiveDataError):
                rls._get_page_with_retries(
                    "https://twins.example/fetch_points", {}, {}, "points", sleep=lambda s: None
                )

    def test_does_not_retry_on_success(self):
        with patch.object(
            rls.requests, "get", return_value=self._response({"vehicles": {}, "has_more": False}),
        ) as mock_get:
            rls._get_page_with_retries(
                "https://twins.example/fetch_points", {}, {}, "points", sleep=lambda s: None
            )
        self.assertEqual(mock_get.call_count, 1)
