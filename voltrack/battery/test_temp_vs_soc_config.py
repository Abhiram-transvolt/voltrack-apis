"""Temp-vs-SOC: SPV registry, API column lists, and upstream error handling.

These guard the bugs found when voltage/current went missing: columns the API does not
have (ULTRATECH, HTTP 500), columns the page never asked for (eim voltage/current), and
the SPV/vendor mapping being copied into several modules that then drifted apart.
"""
import importlib
import json
from types import SimpleNamespace
from unittest import mock

import requests
from django.test import RequestFactory, SimpleTestCase, override_settings

from battery.config.config import (
    BMS_INTANGLES_COLS,
    BMS_TOTAL_VI_COLS,
    BMS_RAW_EKA_COLS,
    BMS_RAW_INTANGLES_COLS,
    VENDOR_FIELD_MAP,
    columns_for,
)
from dashboard import spv_registry
from dashboard.spv_registry import SPV_REGISTRY, bms_api_for, twins_spv_for

# The module shares its name with the view function exported by battery.views.
view = importlib.import_module("battery.views.battery_temp_vs_soc")


class SpvRegistryTests(SimpleTestCase):
    def test_every_spv_has_the_expected_vendor_and_endpoint(self):
        expected = {
            "ULTRATECH": ("intangles", "bms_raw_parsed"),
            "NAGPUR": ("eka", "bms_raw_parsed"),
            "MBMT": ("intangles", "bms"),
            "UMT": ("intangles", "bms"),
            "VECV": ("intangles", "bms"),
            "STAR_CEMENT": ("propel", "bms"),
            "JM_BAXI": ("eim", "bms"),
            "GTI": ("eim", "bms"),
            "JINDAL_STEEL_CEMENT": ("qucev", "bms"),
        }
        self.assertEqual(
            {spv: (c.vendor, c.bms_api) for spv, c in SPV_REGISTRY.items()}, expected
        )

    def test_the_old_lookup_names_are_the_registry_not_copies(self):
        # If someone re-declares these in the old modules the mapping can drift again.
        from dashboard.vendor_spv_list import VENDOR_SPV_LIST, VENDOR_SPV_LIST_SOH
        from vehicle.vendor_spv_list import SPV_VENDOR_MAP

        self.assertIs(VENDOR_SPV_LIST, spv_registry.VENDOR_SPV_LIST)
        self.assertIs(VENDOR_SPV_LIST_SOH, spv_registry.VENDOR_SPV_LIST_SOH)
        self.assertIs(SPV_VENDOR_MAP, spv_registry.SPV_VENDOR_MAP)

    def test_soh_vendor_differs_only_where_it_really_does(self):
        differs = {s for s, c in SPV_REGISTRY.items() if c.soh_vendor != c.vendor}
        self.assertEqual(differs, {"MBMT", "UMT"})

    def test_unknown_spv_uses_the_general_bms_endpoint(self):
        self.assertEqual(bms_api_for("SOMETHING_NEW"), "bms")

    def test_twins_slug_is_lowercase_unless_settings_override_it(self):
        self.assertEqual(twins_spv_for("JM_BAXI"), "jm_baxi")
        self.assertEqual(twins_spv_for("MBMT"), "mbmt")
        with override_settings(TWINS_NAGPUR_SPV="nagpur-x"):
            self.assertEqual(twins_spv_for("NAGPUR"), "nagpur-x")


class ColumnListTests(SimpleTestCase):
    def test_ultratech_raw_parsed_does_not_request_missing_columns(self):
        # These two do not exist in that table; asking for them is an HTTP 500 for every date.
        cols = columns_for("bms_raw_parsed", "intangles")
        self.assertNotIn("cell_temperature_highest", cols)
        self.assertNotIn("cell_temperature_lowest", cols)
        self.assertIn("voltage", cols)
        self.assertIn("current", cols)

    def test_eim_and_propel_columns_ask_for_total_voltage_and_current(self):
        for vendor in ("eim", "propel"):
            self.assertIn("voltage", columns_for("bms", vendor))
            self.assertIn("current", columns_for("bms", vendor))

    def test_eim_columns_ask_for_total_voltage_and_current(self):
        # The API returns only the requested columns; eim reports plain voltage/current.
        cols = columns_for("bms", "eim")
        self.assertIn("voltage", cols)
        self.assertIn("current", cols)

    def test_every_mapped_voltage_and_current_field_is_actually_requested(self):
        # A field the mapping reads but the request omits silently yields an empty chart.
        for api_key, vendor, family in (
            ("bms_raw_parsed", "intangles", "intangles"),
            ("bms_raw_parsed", "eka", "eka"),
            ("bms", "intangles", "intangles"),
            ("bms", "eim", "intangles"),
        ):
            cols = set(columns_for(api_key, vendor))
            fmap = VENDOR_FIELD_MAP[family]
            for series in ("voltage", "current"):
                self.assertTrue(
                    cols & set(fmap[series]),
                    f"{api_key}/{vendor}: none of {fmap[series]} is requested",
                )

    def test_the_view_uses_the_shared_lists(self):
        self.assertIs(view._columns_for, columns_for)
        self.assertEqual(columns_for("bms_raw_parsed", "eka"), BMS_RAW_EKA_COLS)
        self.assertEqual(columns_for("bms_raw_parsed", "intangles"), BMS_RAW_INTANGLES_COLS)
        self.assertEqual(columns_for("bms", "propel"), BMS_TOTAL_VI_COLS)
        self.assertEqual(columns_for("bms", "intangles"), BMS_INTANGLES_COLS)

    def test_intangles_bms_does_not_request_plain_voltage_or_current(self):
        # Not known to exist in that table: a missing column fails the whole request.
        cols = columns_for("bms", "intangles")
        self.assertNotIn("voltage", cols)
        self.assertNotIn("current", cols)
        self.assertIn("hves1_voltage_level", cols)


class ExtractFieldsTests(SimpleTestCase):
    def test_eim_total_voltage_and_current_reach_the_chart(self):
        record = {"voltage": 612.4, "current": -18.2, "soc": 71, "cell_temperature_highest": 33.0}
        fields = view.extract_fields(record, "eim")
        self.assertEqual(fields["voltage"], 612.4)
        self.assertEqual(fields["current"], -18.2)

    def test_vecv_voltage_comes_from_hves1_and_current_is_absent(self):
        record = {"hves1_voltage_level": 540.1, "hves1_current": None, "soc": 55}
        fields = view.extract_fields(record, "intangles")
        self.assertEqual(fields["voltage"], 540.1)
        self.assertIsNone(fields["current"])


class UpstreamErrorTests(SimpleTestCase):
    @staticmethod
    def _exc(status, payload):
        response = SimpleNamespace(status_code=status, json=lambda: payload)
        return SimpleNamespace(response=response)

    def test_a_rejected_request_does_not_echo_the_services_text(self):
        detail = "Invalid registration_number '<IMG SRC=X ONERROR=alert(1)>'."
        response = view._upstream_error_response(self._exc(400, {"detail": detail}))
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("IMG", json.loads(response.content)["error"])

    def test_a_non_object_error_body_does_not_crash(self):
        for payload in ("plain string", None, []):
            response = view._upstream_error_response(self._exc(422, payload))
            self.assertEqual(response.status_code, 502)

    def test_a_422_validation_list_is_shown_as_a_rejection_not_an_outage(self):
        items = [{"loc": ["query", "registration_number"], "msg": "bad format"}]
        for payload in ({"detail": items}, items):
            response = view._upstream_error_response(self._exc(422, payload))
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("bad format", json.loads(response.content)["error"])

    def test_an_upstream_crash_does_not_leak_internals(self):
        detail = "Query execution failed: Athena query failed: COLUMN_NOT_FOUND ..."
        response = view._upstream_error_response(self._exc(500, {"detail": detail}))
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("Athena", json.loads(response.content)["error"])

    def test_no_response_at_all_is_treated_as_an_outage(self):
        response = view._upstream_error_response(SimpleNamespace(response=None))
        self.assertEqual(response.status_code, 502)

    def test_a_very_long_or_unreadable_reason_falls_back_to_the_generic_message(self):
        for payload in ({"detail": "x" * 500}, {"detail": 12345}):
            response = view._upstream_error_response(self._exc(400, payload))
            self.assertEqual(response.status_code, 502)


class UpstreamNotFoundTests(SimpleTestCase):
    @staticmethod
    def _exc(status, payload):
        return SimpleNamespace(response=SimpleNamespace(status_code=status, json=lambda: payload))

    def test_a_bare_404_is_an_outage_not_no_data(self):
        # A wrong base URL or a renamed route answers {"detail": "Not Found"}.
        with self.assertLogs(view.logger, level="ERROR"):
            response = view._upstream_error_response(self._exc(404, {"detail": "Not Found"}))
        self.assertEqual(response.status_code, 502)

    def test_a_404_that_explains_itself_is_shown(self):
        response = view._upstream_error_response(self._exc(404, {"detail": "Vehicle MH12AB1234 is not registered."}))
        self.assertEqual(response.status_code, 400)


class UpstreamRequestEncodingTests(SimpleTestCase):
    def _capture(self, call):
        seen = {}

        def fake_get(url, headers=None, params=None, timeout=None):
            seen["url"], seen["params"] = url, params
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"data": []})

        with mock.patch.object(view.requests, "get", fake_get), override_settings(VOLTRACK_API_BASE_URL="http://api/v1"):
            call()
        return seen, requests.Request("GET", seen["url"], params=seen["params"]).prepare().url

    def test_a_registration_number_cannot_add_upstream_parameters(self):
        seen, sent = self._capture(
            lambda: view.fetch_bms("intangles", "MBMT", "X&spv=NAGPUR", "2026-12-03", columns=["a", "b"])
        )
        self.assertEqual(seen["params"]["registration_number"], "X&spv=NAGPUR")
        self.assertEqual(seen["params"]["spv"], "MBMT")
        self.assertEqual(sent.count("spv=MBMT"), 1)
        self.assertNotIn("spv=NAGPUR", sent)
        self.assertIn("registration_number=X%26spv%3DNAGPUR", sent)

    def test_cursors_survive_the_round_trip(self):
        # base64 cursors contain + / = which must not be read back as spaces or separators
        cursor = "MjAyNi0xMS0yNiAwNjox+/=="
        seen, sent = self._capture(
            lambda: view.fetch_bms_raw_parsed("intangles", "ULTRATECH", "MH12AB1234", "2026-12-03", cursor=cursor)
        )
        self.assertEqual(seen["params"]["cursor"], cursor)
        self.assertNotIn("cursor=MjAyNi0xMS0yNiAwNjox+/", sent)

    def test_mcu_does_not_send_columns(self):
        seen, _ = self._capture(
            lambda: view.fetch_mcu_raw_parsed("intangles", "MBMT", "MH12AB1234", "2026-12-03", columns=["x"])
        )
        self.assertNotIn("columns", seen["params"])


class ProjectOverrideTests(SimpleTestCase):
    """?spv= must not let a user read a project they have no access to."""

    @staticmethod
    def _request(spv=None, session_project="MBMT", superuser=False):
        request = RequestFactory().get("/battery/api/temp-vs-soc/", {"registration_number": "MH12AB1234", **({"spv": spv} if spv else {})})
        request.session = {"selected_project": session_project}
        request.user = SimpleNamespace(is_superuser=superuser, is_authenticated=True, username="u")
        return request

    def test_no_override_or_the_same_project_needs_no_check(self):
        with mock.patch.object(view.RBACService, "can_access_project_url") as check:
            self.assertEqual(view._requested_project(self._request()), "MBMT")
            self.assertEqual(view._requested_project(self._request(spv="mbmt")), "MBMT")
        check.assert_not_called()

    def test_an_override_needs_access_to_that_project(self):
        with mock.patch.object(view.RBACService, "can_access_project_url", return_value=True) as check:
            self.assertEqual(view._requested_project(self._request(spv="nagpur")), "NAGPUR")
        check.assert_called_once()
        with mock.patch.object(view.RBACService, "can_access_project_url", return_value=False):
            self.assertIs(view._requested_project(self._request(spv="nagpur")), view._ACCESS_DENIED)

    def test_a_session_with_no_project_is_not_reported_as_denied(self):
        request = self._request(session_project=None)
        self.assertIsNone(view._requested_project(request))

    def test_superusers_may_use_any_project(self):
        with mock.patch.object(view.RBACService, "can_access_project_url", return_value=False):
            self.assertEqual(view._requested_project(self._request(spv="NAGPUR", superuser=True)), "NAGPUR")

    def test_the_api_refuses_before_calling_the_data_service(self):
        with mock.patch.object(view.RBACService, "can_access_project_url", return_value=False),                 mock.patch.object(view, "fetch_bms", side_effect=AssertionError("upstream must not be called")),                 mock.patch.object(view, "fetch_bms_raw_parsed", side_effect=AssertionError("upstream must not be called")),                 mock.patch.object(view, "fetch_twins_temp_soc", side_effect=AssertionError("upstream must not be called")):
            response = view.battery_temp_vs_soc_api.__wrapped__(self._request(spv="NAGPUR"))
        self.assertEqual(response.status_code, 403)

    def test_the_page_refuses_too(self):
        with mock.patch.object(view.RBACService, "can_access_project_url", return_value=False),                 mock.patch.object(view, "render") as render:
            view.battery_temp_vs_soc.__wrapped__(self._request(spv="NAGPUR"))
        self.assertEqual(render.call_args.kwargs.get("status"), 403)


class OtherViewsProjectOverrideTests(SimpleTestCase):
    """The motor-temp and speed views must apply the same ?spv= check."""

    def test_they_refuse_a_project_the_user_cannot_access(self):
        import importlib
        motor = importlib.import_module("vehicle.views.vehicle_motor_temp_vs_time")
        speed = importlib.import_module("reports.views.speed_vs_time_report")
        request = ProjectOverrideTests._request(spv="NAGPUR")
        with mock.patch.object(view.RBACService, "can_access_project_url", return_value=False):
            for fn in (motor.vehicle_motor_temp_vs_time, motor.vehicle_motor_temp_vs_time_api,
                       speed.speed_vs_time_report, speed.speed_vs_time_report_api):
                self.assertEqual(fn.__wrapped__(request).status_code, 403, fn.__name__)
