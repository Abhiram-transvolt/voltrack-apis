"""
Regression test: the Vehicle Timestamps page (vehicle/timestamps/) now joins
in Depot (all projects) and Vehicle Type/Length (MBMT, UMT, NAGPUR only) from
the Vehicle master (dashboard.models.Vehicle), keyed by registration number,
instead of showing timestamp/connectivity data alone. The "Model" column has
been removed entirely.
"""

from __future__ import annotations

from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase
from django.contrib.sessions.backends.db import SessionStore

from dashboard.models import ModelType, Vehicle, Vendor
from vehicle.views.vehicle_timestamps_view import vehicle_timestamps_view


class VehicleTimestampsDepotModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="vt-depot-tester", password="x")
        self.factory = RequestFactory()

        vendor = Vendor.objects.create(
            vendor_name="Acme", vendor_support_email="a@example.com",
            transvolt_contact_email="b@example.com",
        )
        self.model_type = ModelType.objects.create(
            vendor=vendor, model_number="ACME-9000", category="bus",
        )
        Vehicle.objects.create(
            registration_number="MH12AB1234", depot="Pune Depot", model=self.model_type,
            vehicle_type="Bus", length="12m",
        )
        # Deliberately no Vehicle master row for this one.
        # (registration_number="MH12AB9999")

    def _fake_twins_response(self, payload):
        resp = Mock()
        resp.raise_for_status = Mock()
        resp.json.return_value = payload
        return resp

    def _get(self, selected_project="ULTRATECH"):
        request = self.factory.get("/vehicle/timestamps/")
        request.user = self.user
        request.session = SessionStore()
        request.session["selected_project"] = selected_project
        return vehicle_timestamps_view(request)

    def _get_with_captured_row(self, selected_project):
        from django.test.signals import template_rendered

        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "data" in context:
                captured["data"] = list(context["data"])
                captured["show_type_length_columns"] = context.get("show_type_length_columns")

        template_rendered.connect(on_render)
        try:
            response = self._get(selected_project=selected_project)
        finally:
            template_rendered.disconnect(on_render)
        return response, captured

    def test_known_vehicle_shows_depot_always(self):
        payload = [
            {
                "spv": "ultratech", "vendor": "intangles",
                "registration_number": "mh12ab1234",  # lower-case on purpose
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
        ]
        with patch("vehicle.views.vehicle_timestamps_view.requests.get",
                    return_value=self._fake_twins_response(payload)):
            response, captured = self._get_with_captured_row("ULTRATECH")

        self.assertEqual(response.status_code, 200)
        row = captured["data"][0]
        self.assertEqual(row["depot"], "Pune Depot")
        # ULTRATECH is not in {MBMT, UMT, NAGPUR}, so Vehicle Type/Length
        # columns must not be shown, even though the row data is present.
        self.assertFalse(captured["show_type_length_columns"])

    def test_vehicle_type_and_length_shown_for_mbmt(self):
        payload = [
            {
                "spv": "mbmt", "vendor": "eka",
                "registration_number": "mh12ab1234",
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
        ]
        with patch("vehicle.views.vehicle_timestamps_view.requests.get",
                    return_value=self._fake_twins_response(payload)):
            response, captured = self._get_with_captured_row("MBMT")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(captured["show_type_length_columns"])
        row = captured["data"][0]
        self.assertEqual(row["depot"], "Pune Depot")
        self.assertEqual(row["vehicle_type"], "Bus")
        self.assertEqual(row["length"], "12m")

    def test_vehicle_not_in_master_shows_placeholder(self):
        payload = [
            {
                "spv": "mbmt", "vendor": "eka",
                "registration_number": "MH12AB9999",
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
        ]
        from django.test.signals import template_rendered

        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "data" in context:
                captured["data"] = list(context["data"])

        template_rendered.connect(on_render)
        try:
            with patch("vehicle.views.vehicle_timestamps_view.requests.get",
                        return_value=self._fake_twins_response(payload)):
                response = self._get(selected_project="MBMT")
        finally:
            template_rendered.disconnect(on_render)

        self.assertEqual(response.status_code, 200)
        row = captured["data"][0]
        self.assertEqual(row["registration_number"], "MH12AB9999")
        self.assertEqual(row["depot"], "-")
        self.assertEqual(row["vehicle_type"], "-")
        self.assertEqual(row["length"], "-")
        self.assertNotIn("model", row)

    def test_csv_export_includes_depot_but_not_model(self):
        payload = [
            {
                "spv": "ultratech", "vendor": "intangles",
                "registration_number": "MH12AB1234",
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
        ]
        request = self.factory.get("/vehicle/timestamps/", {"export_csv": "true"})
        request.user = self.user
        request.session = SessionStore()
        request.session["selected_project"] = "ULTRATECH"

        with patch("vehicle.views.vehicle_timestamps_view.requests.get",
                    return_value=self._fake_twins_response(payload)):
            response = vehicle_timestamps_view(request)

        content = response.content.decode()
        self.assertIn("Depot", content)
        self.assertNotIn("Model", content)
        self.assertNotIn("Vehicle Type", content)
        self.assertNotIn("Length", content)
        self.assertIn("Pune Depot", content)

    def test_csv_export_includes_vehicle_type_and_length_for_nagpur(self):
        payload = [
            {
                "spv": "nagpur", "vendor": "eka",
                "registration_number": "MH12AB1234",
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
        ]
        request = self.factory.get("/vehicle/timestamps/", {"export_csv": "true"})
        request.user = self.user
        request.session = SessionStore()
        request.session["selected_project"] = "NAGPUR"

        with patch("vehicle.views.vehicle_timestamps_view.requests.get",
                    return_value=self._fake_twins_response(payload)):
            response = vehicle_timestamps_view(request)

        content = response.content.decode()
        self.assertIn("Vehicle Type", content)
        self.assertIn("Length", content)
        self.assertIn("Bus", content)
        self.assertIn("12m", content)
        # Length column comes before Vehicle Type in both header and row.
        header_line = content.splitlines()[0]
        self.assertLess(header_line.index("Length"), header_line.index("Vehicle Type"))
        row_line = content.splitlines()[1]
        self.assertLess(row_line.index("12m"), row_line.index("Bus"))

    def test_depot_filter_narrows_results(self):
        Vehicle.objects.create(
            registration_number="MH14CD5678", depot="Nashik Depot",
            vehicle_type="Truck", length="9m",
        )
        payload = [
            {
                "spv": "ultratech", "vendor": "intangles",
                "registration_number": "MH12AB1234",
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
            {
                "spv": "ultratech", "vendor": "intangles",
                "registration_number": "MH14CD5678",
                "geo_status": "available", "obd_status": "available",
                "latest_gps_timestamp": None, "latest_obd_timestamp": None,
                "updated_at": "",
            },
        ]
        request = self.factory.get("/vehicle/timestamps/", {"depot": "Nashik Depot"})
        request.user = self.user
        request.session = SessionStore()
        request.session["selected_project"] = "ULTRATECH"

        from django.test.signals import template_rendered

        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "data" in context:
                captured["data"] = list(context["data"])

        template_rendered.connect(on_render)
        try:
            with patch("vehicle.views.vehicle_timestamps_view.requests.get",
                        return_value=self._fake_twins_response(payload)):
                response = vehicle_timestamps_view(request)
        finally:
            template_rendered.disconnect(on_render)

        self.assertEqual(response.status_code, 200)
        rows = captured["data"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["registration_number"], "MH14CD5678")
