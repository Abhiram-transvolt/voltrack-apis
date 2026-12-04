"""Temp-vs-SOC: SPV registry, API column lists, and upstream error handling.

These guard the bugs found when voltage/current went missing: columns the API does not
have (ULTRATECH, HTTP 500), columns the page never asked for (eim voltage/current), and
the SPV/vendor mapping being copied into several modules that then drifted apart.
"""
import importlib
import json
from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from battery.config.config import (
    BMS_INTANGLES_COLS,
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

    def test_view_helpers_delegate_to_the_registry(self):
        for spv in SPV_REGISTRY:
            self.assertEqual(view._which_api(spv), bms_api_for(spv))
            self.assertEqual(view._twins_spv(spv), twins_spv_for(spv))


class ColumnListTests(SimpleTestCase):
    def test_ultratech_raw_parsed_does_not_request_missing_columns(self):
        # These two do not exist in that table; asking for them is an HTTP 500 for every date.
        cols = columns_for("bms_raw_parsed", "intangles")
        self.assertNotIn("cell_temperature_highest", cols)
        self.assertNotIn("cell_temperature_lowest", cols)
        self.assertIn("voltage", cols)
        self.assertIn("current", cols)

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
        self.assertEqual(columns_for("bms", "propel"), BMS_INTANGLES_COLS)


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

    def test_a_rejected_request_shows_the_services_reason(self):
        detail = "Invalid registration_number 'ML11A0398'. Must be the full 10-character vehicle registration number."
        response = view._upstream_error_response(self._exc(400, {"detail": detail}))
        self.assertEqual(response.status_code, 400)
        self.assertIn(detail, json.loads(response.content)["error"])

    def test_an_upstream_crash_does_not_leak_internals(self):
        detail = "Query execution failed: Athena query failed: COLUMN_NOT_FOUND ..."
        response = view._upstream_error_response(self._exc(500, {"detail": detail}))
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("Athena", json.loads(response.content)["error"])

    def test_no_response_at_all_is_treated_as_an_outage(self):
        response = view._upstream_error_response(SimpleNamespace(response=None))
        self.assertEqual(response.status_code, 502)

    def test_a_very_long_or_unreadable_reason_falls_back_to_the_generic_message(self):
        for payload in ({"detail": "x" * 500}, {"detail": ["not", "a", "string"]}):
            response = view._upstream_error_response(self._exc(400, payload))
            self.assertEqual(response.status_code, 502)
