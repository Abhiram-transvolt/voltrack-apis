"""
Raw Data Dump: back-to-back starts, the vehicle limits, and the 24 Hrs Live Data workbook build.

* A second request that arrives together with a first one passes the early cooldown check, so the
  cooldown is checked again once the user's requests are serialized.
* The 90-days tab takes exactly one registration number; the 24 Hrs tab takes up to
  ``LIVE_MAX_VEHICLES_PER_REQUEST`` plates (each counted once).
"""
from __future__ import annotations

import importlib
import io
from datetime import timedelta
from unittest.mock import patch

import openpyxl
from django.contrib.auth.models import Group, User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from dashboard.models import GroupAccess, Page, Project, RawDataExport, RawLiveDataJob, Vehicle
from dashboard.services import raw_live_data_service as rls

# (`dashboard.views.raw_data_dump` the name is the view function; this is the module)
views = importlib.import_module("dashboard.views.raw_data_dump")

ISOLATED_CACHE = override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "raw-start-tests"}}
)


@ISOLATED_CACHE
class StartRequestTests(TestCase):
    def setUp(self):
        project = Project.objects.create(name="ULTRATECH", is_active=True)
        page, _ = Page.objects.get_or_create(code="5001", defaults={"name": "Raw Data Dump"})
        group = Group.objects.create(name="Raw Dumpers")
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username="raw-start", password="x", is_superuser=True)
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session["selected_project"] = "ULTRATECH"
        session.save()
        for n in range(1, 8):
            Vehicle.objects.create(registration_number=f"MH01AA000{n}", project_name="ULTRATECH")

    def _live(self, **data):
        payload = {"scope": "vehicle", "points_columns": ["latitude"], **data}
        with patch("dashboard.tasks.enqueue_raw_live_export", return_value=None):
            return self.client.post("/ultratech/raw-data-dump/live/start/", payload)

    def _early_check_passes_then_real(self):
        real = views._cooldown_response
        calls = []

        def check(user, feature):
            calls.append(feature)
            return None if len(calls) == 1 else real(user, feature)

        return check

    def test_a_second_24_hr_start_that_slipped_past_the_early_check_is_stopped_under_the_lock(self):
        RawLiveDataJob.objects.create(user=self.user, scope="vehicle", registration_number="MH01AA0001", spv="ULTRATECH",
                                      datasets=["points"], columns={"points": ["latitude"]})
        with patch.object(views, "_cooldown_response", self._early_check_passes_then_real()):
            resp = self._live(registration_number="MH01AA0002")
        self.assertEqual(resp.status_code, 429, resp.content)
        self.assertTrue(resp.json()["cooldown"])
        self.assertEqual(RawLiveDataJob.objects.count(), 1)

    def test_a_90_day_start_that_slipped_past_the_early_check_is_stopped_under_the_lock(self):
        RawDataExport.objects.create(user=self.user, scope="fleet", vendor="eka", spv="ultratech",
                                     start_date=timezone.localdate(), end_date=timezone.localdate(), datasets=["location"])
        with patch.object(views, "_cooldown_response", self._early_check_passes_then_real()), \
                patch("dashboard.tasks.enqueue_raw_data_export", return_value=None):
            resp = self.client.post("/ultratech/raw-data-dump/export/start/", {
                "scope": "fleet",
                "start_date": (timezone.localdate() - timedelta(days=2)).isoformat(),
                "end_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
                "location_columns": ["latitude"],
            })
        self.assertEqual(resp.status_code, 429, resp.content)
        self.assertEqual(RawDataExport.objects.count(), 1)

    def test_a_start_after_the_cooldown_goes_through(self):
        old = RawLiveDataJob.objects.create(user=self.user, scope="vehicle", registration_number="MH01AA0001", spv="ULTRATECH",
                                            datasets=["points"], columns={"points": ["latitude"]})
        RawLiveDataJob.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(seconds=views.EXPORT_COOLDOWN_SECONDS + 5))
        resp = self._live(registration_number="MH01AA0002")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(RawLiveDataJob.objects.count(), 2)

    def test_the_24_hr_tab_takes_up_to_the_limit_and_counts_each_plate_once(self):
        limit = views.LIVE_MAX_VEHICLES_PER_REQUEST
        plates = [f"MH01AA000{n}" for n in range(1, limit + 2)]
        too_many = self._live(registration_number=",".join(plates))
        self.assertEqual(too_many.status_code, 400)
        self.assertIn(f"up to {limit} vehicles", too_many.json()["errors"][0])
        self.assertFalse(RawLiveDataJob.objects.exists())

        repeated = ",".join(plates[:limit] + [plates[0], plates[1]])      # `limit` different plates
        ok = self._live(registration_number=repeated)
        self.assertEqual(ok.status_code, 200, ok.content)

    def test_the_plates_are_stored_clean_for_twins(self):
        self._live(registration_number=" mh01aa0001 , MH01AA0002,,mh01aa0001 ")
        self.assertEqual(RawLiveDataJob.objects.get().registration_number, "MH01AA0001,MH01AA0002")

    def test_the_90_day_export_takes_one_registration_number_only(self):
        resp = self.client.post("/ultratech/raw-data-dump/export/start/", {
            "scope": "vehicle", "registration_number": "MH01AA0001,MH01AA0002",
            "start_date": (timezone.localdate() - timedelta(days=2)).isoformat(),
            "end_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
            "location_columns": ["latitude"],
        })
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(any("is not a vehicle" in e for e in resp.json()["errors"]))
        self.assertFalse(RawDataExport.objects.exists())


class WorkbookTests(TestCase):
    def build(self, rows, columns):
        data = rls.build_multi_sheet_workbook([("Geolocation", rows, columns)])
        return openpyxl.load_workbook(io.BytesIO(data))["Geolocation"]

    def test_numbers_stay_numbers_and_text_stays_text(self):
        ws = self.build([{"a": 12.5, "b": "MH01", "c": 7, "d": True, "e": None}], ["a", "b", "c", "d", "e"])
        row = [c.value for c in ws[2]]
        self.assertEqual(row[:4], [12.5, "MH01", 7, True])
        self.assertIsNone(row[4])

    def test_text_that_looks_like_a_formula_or_a_number_is_kept_as_text(self):
        ws = self.build([{"a": "=SUM(A1:A2)", "b": "0123", "c": "http://x.test"}], ["a", "b", "c"])
        self.assertEqual([c.value for c in ws[2]], ["=SUM(A1:A2)", "0123", "http://x.test"])
        self.assertEqual(ws["A2"].data_type, "s")
        self.assertEqual(ws["B2"].data_type, "s")

    def test_nested_values_become_json_text(self):
        ws = self.build([{"a": {"x": 1}, "b": [1, 2]}], ["a", "b"])
        self.assertEqual([c.value for c in ws[2]], ['{"x": 1}', "[1, 2]"])

    def test_nan_and_infinity_do_not_break_the_build(self):
        ws = self.build([{"a": float("nan"), "b": float("inf"), "c": 1}], ["a", "b", "c"])
        self.assertEqual(ws["C2"].value, 1)

    def test_header_filter_and_row_count(self):
        ws = self.build([{"a": i} for i in range(5)], ["a"])
        self.assertEqual(ws.auto_filter.ref, "A1:A6")
        self.assertEqual(ws.max_row, 6)
        self.assertTrue(ws["A1"].font.bold)

    def test_a_long_sheet_name_is_cut_to_the_excel_limit(self):
        data = rls.build_multi_sheet_workbook([("x" * 50, [], ["a"])])
        self.assertEqual(len(openpyxl.load_workbook(io.BytesIO(data)).sheetnames[0]), 31)


@ISOLATED_CACHE
class LiveFleetAdminOnlyTests(TestCase):
    """Entire-fleet 24 Hrs Live Data is for admins (is_staff/superuser); everyone else only gets Vehicle(s)."""

    def setUp(self):
        project = Project.objects.create(name="ULTRATECH", is_active=True)
        page, _ = Page.objects.get_or_create(code="5001", defaults={"name": "Raw Data Dump"})
        group = Group.objects.create(name="Raw Dumpers 2")
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.admin = self._user("live-admin", group, is_superuser=True)
        self.normal = self._user("live-normal", group)
        Vehicle.objects.create(registration_number="MH01AA0001", project_name="ULTRATECH")

    def _user(self, name, group, **extra):
        user = User.objects.create_user(username=name, password="x", **extra)
        user.profile.group = group
        user.profile.save()
        return user

    def _client(self, user):
        client = Client()
        client.force_login(user)
        session = client.session
        session["selected_project"] = "ULTRATECH"
        session.save()
        return client

    @staticmethod
    def _live_block(resp):
        html = resp.content.decode()
        start = html.index('id="rdd-live-seg"')
        return html[start:html.index("</div>", start)]

    def test_admin_sees_entire_fleet_and_vehicles(self):
        block = self._live_block(self._client(self.admin).get("/ultratech/raw-data-dump/"))
        self.assertIn('data-scope="fleet"', block)
        self.assertIn('data-scope="vehicle"', block)

    def test_a_normal_user_sees_only_vehicles(self):
        resp = self._client(self.normal).get("/ultratech/raw-data-dump/")
        block = self._live_block(resp)
        self.assertNotIn('data-scope="fleet"', block)
        self.assertIn('data-scope="vehicle"', block)
        self.assertNotIn('id="live-sum-scope">Entire fleet', resp.content.decode())
        self.assertContains(resp, 'id="live-sum-scope">Vehicle(s)')

    def test_a_normal_user_cannot_start_a_fleet_pull_by_hand(self):
        with patch("dashboard.tasks.enqueue_raw_live_export", return_value=None):
            resp = self._client(self.normal).post("/ultratech/raw-data-dump/live/start/", {
                "scope": "fleet", "points_columns": ["latitude"]})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(RawLiveDataJob.objects.exists())

    def test_the_admin_can_start_a_fleet_pull(self):
        with patch("dashboard.tasks.enqueue_raw_live_export", return_value=None):
            resp = self._client(self.admin).post("/ultratech/raw-data-dump/live/start/", {
                "scope": "fleet", "points_columns": ["latitude"]})
        self.assertEqual(resp.status_code, 200, resp.content)
