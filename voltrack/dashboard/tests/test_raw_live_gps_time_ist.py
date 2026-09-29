"""
The 24 Hrs Live Data Excel now adds a derived ``gps_time_ist`` column right
next to ``gps_time`` on both the Geolocation and BMS sheets -- gps_time comes
back from TWINS in UTC, and readers shouldn't have to do the +5:30
conversion by hand.
"""

from __future__ import annotations

from io import BytesIO
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.core.files.storage import default_storage
from django.test import TestCase
from openpyxl import load_workbook

from dashboard.models import RawLiveDataJob
from dashboard.services import raw_live_data_service as rls
from dashboard.tasks import run_raw_live_export


class GpsTimeToIstTests(TestCase):
    # 1790667113 (epoch seconds) == 2026-09-29 07:31:53 UTC == 2026-09-29
    # 13:01:53 IST. Same instant, in milliseconds: 1790667113000.

    def test_epoch_seconds_as_int(self):
        self.assertEqual(rls.gps_time_to_ist(1790667113), "2026-09-29 13:01:53")

    def test_epoch_seconds_as_string(self):
        # TWINS' actual real-world format -- what broke this the first time.
        self.assertEqual(rls.gps_time_to_ist("1790667113"), "2026-09-29 13:01:53")

    def test_epoch_milliseconds_as_int(self):
        self.assertEqual(rls.gps_time_to_ist(1790667113000), "2026-09-29 13:01:53")

    def test_epoch_milliseconds_as_string(self):
        self.assertEqual(rls.gps_time_to_ist("1790667113000"), "2026-09-29 13:01:53")

    def test_epoch_milliseconds_with_sub_second_precision(self):
        self.assertEqual(rls.gps_time_to_ist(1790667113123), "2026-09-29 13:01:53")

    def test_utc_space_separated_format(self):
        # 2026-09-29 06:01:00 UTC == 2026-09-29 11:31:00 IST.
        self.assertEqual(rls.gps_time_to_ist("2026-09-29 06:01:00"), "2026-09-29 11:31:00")

    def test_utc_z_suffixed_iso_format(self):
        self.assertEqual(rls.gps_time_to_ist("2026-09-29T06:01:00Z"), "2026-09-29 11:31:00")

    def test_blank_value_returns_empty_string(self):
        self.assertEqual(rls.gps_time_to_ist(""), "")
        self.assertEqual(rls.gps_time_to_ist(None), "")

    def test_unparseable_value_returns_empty_string_not_a_crash(self):
        self.assertEqual(rls.gps_time_to_ist("not-a-timestamp"), "")


class WithGpsTimeIstTests(TestCase):
    def test_inserts_column_right_after_gps_time_and_fills_every_row(self):
        rows = [
            {"registration_number": "MH12AB1234", "gps_time": "2026-09-29 06:01:00"},
            {"registration_number": "MH12AB5678", "gps_time": "2026-09-29 07:15:00"},
        ]
        columns = ["registration_number", "gps_time", "spv"]

        out_columns = rls.with_gps_time_ist(rows, columns)

        self.assertEqual(out_columns, ["registration_number", "gps_time", "gps_time_ist", "spv"])
        self.assertEqual(rows[0]["gps_time_ist"], "2026-09-29 11:31:00")
        self.assertEqual(rows[1]["gps_time_ist"], "2026-09-29 12:45:00")

    def test_no_op_when_gps_time_not_in_columns(self):
        rows = [{"registration_number": "MH12AB1234"}]
        columns = ["registration_number", "spv"]

        out_columns = rls.with_gps_time_ist(rows, columns)

        self.assertEqual(out_columns, columns)
        self.assertNotIn("gps_time_ist", rows[0])


class LiveExportGpsTimeIstIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="gps-ist-tester", password="x")
        self.job = RawLiveDataJob.objects.create(
            user=self.user, scope=RawLiveDataJob.Scope.FLEET, spv="ULTRATECH",
            datasets=["points", "obd"],
            columns={
                "points": ["registration_number", "gps_time", "latitude"],
                "obd": ["registration_number", "gps_time", "a_max_cell_volt"],
            },
        )

    def _fake(self, dataset, **kwargs):
        # Real TWINS gps_time is epoch seconds (as a string), not an ISO
        # string -- 1790667113 == 2026-09-29 07:31:53 UTC == 13:01:53 IST.
        return (
            [{"registration_number": "MH12AB1234", "gps_time": "1790667113",
              "latitude": "18.5", "a_max_cell_volt": "55"}],
            {"truncated": False},
        )

    def test_both_sheets_get_a_gps_time_ist_column_with_converted_values(self):
        saved = {}

        def _fake_save(path, content):
            saved["bytes"] = content.read()
            return "fake/path.xlsx"

        with patch.object(rls, "vendor_for", return_value="intangles"), \
             patch.object(rls, "fetch_live_points", side_effect=self._fake), \
             patch.object(default_storage, "save", side_effect=_fake_save):
            run_raw_live_export.run(self.job.id)

        self.job.refresh_from_db()
        self.assertEqual(self.job.status, RawLiveDataJob.Status.SUCCEEDED)

        wb = load_workbook(BytesIO(saved["bytes"]))
        for sheet_name in ("Geolocation", "BMS"):
            ws = wb[sheet_name]
            header = next(ws.iter_rows(values_only=True))
            self.assertIn("gps_time_ist", header)
            data_row = list(ws.iter_rows(values_only=True))[1]
            row_dict = dict(zip(header, data_row))
            self.assertEqual(row_dict["gps_time_ist"], "2026-09-29 13:01:53")
