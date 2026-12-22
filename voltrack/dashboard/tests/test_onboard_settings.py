from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.conf import settings
from django.urls import reverse

from dashboard import raw_data_columns, spv_registry as reg
from dashboard.services import project_data_check as check
from dashboard.services import project_onboarding as onboarding

BASE = {"name": "Acme Cement", "code": "ACM", "vendor": "qucev", "fleet_size": "3", "color": "teal"}


class NewSettingsTests(TestCase):
    def test_every_setting_reaches_the_project_config(self):
        clean, errors = onboarding.validate({
            **BASE, "soh_api_vendor": "Intangles", "alerts_vendor": "eka", "soc_jumps_vendor": "iplt",
            "timestamp_vendors": "Intangles, IPLT", "soh_stale": "1", "motor_temp_daily": "1",
            "temperature_missing": "1", "missing_pack_c": "1", "swappable_batteries": "1", "dtc_extra_column": "1",
            "voltage_over": "710", "voltage_under": "600", "odometer_floor": "500", "title": "Acme", "side_label": "ACME",
            "features": ["dtc"]})
        self.assertEqual(errors, {})
        config = onboarding.build_config(clean)
        self.assertEqual((config.soh_api_vendor, config.alerts_vendor, config.soc_jumps_vendor),
                         ("intangles", "eka", "iplt"))
        self.assertEqual(config.timestamp_vendors, ("intangles", "iplt"))
        self.assertTrue(config.soh_stale and config.motor_temp_daily and config.missing_pack_c
                        and config.swappable_batteries and config.dtc_extra_column)
        self.assertFalse(config.temperature_reported)
        self.assertEqual((config.voltage_limits, config.odometer_floor, config.title, config.side_label),
                         ((710, 600), 500, "Acme", "ACME"))

    def test_blank_settings_keep_the_defaults(self):
        config = onboarding.build_config(onboarding.validate(BASE)[0])
        self.assertEqual((config.soc_jumps_vendor, config.voltage_limits, config.alerts_vendor),
                         ("qucev", reg.DEFAULT_VOLTAGE_LIMITS, None))
        self.assertTrue(config.temperature_reported)

    def test_mistakes_are_named(self):
        _, errors = onboarding.validate({**BASE, "alerts_vendor": "bad vendor!", "voltage_over": "500",
                                         "voltage_under": "600", "odometer_floor": "-1", "title": "<b>"})
        self.assertEqual(set(errors), {"alerts_vendor", "voltage_over", "odometer_floor", "title"})

    def test_raw_data_dump_needs_columns_to_copy(self):
        _, errors = onboarding.validate({**BASE, "features": ["raw_data_dump"]})
        self.assertIn("raw_columns_like", errors)
        _, errors = onboarding.validate({**BASE, "features": ["raw_data_dump"], "raw_columns_like": "ultratech"})
        self.assertNotIn("raw_columns_like", errors)

    def test_every_box_has_a_note_saying_which_pages_use_it(self):
        groups = onboarding.advanced_fields({}, {})
        fields = [field for group in groups for field in group["fields"]]
        self.assertTrue(fields and all(field["pages"] for field in fields))
        self.assertEqual([f["name"] for f in fields], onboarding.SETTING_NAMES)

    def test_copying_a_project_carries_the_new_settings(self):
        preset = onboarding.presets()["ULTRATECH"]
        self.assertEqual(preset["raw_columns_like"], "ULTRATECH")
        self.assertIn("soh_stale", preset)
        self.assertEqual(onboarding.presets()["JINDAL_STEEL_CEMENT"]["motor_temp_daily"], True)


class RawColumnsTests(TestCase):
    def tearDown(self):
        reg.set_added_projects({})

    def test_a_project_borrows_the_columns_of_the_one_it_copies(self):
        mapping = raw_data_columns.BMS_CAN_RAW_DATA_COLUMNS
        self.assertIsNone(raw_data_columns.resolve_spv_columns(mapping, "ACME_CEMENT"))
        config = onboarding.build_config({**onboarding.validate(BASE)[0], "key": "ACME_CEMENT",
                                          "raw_columns_like": "ULTRATECH"})
        reg.set_added_projects({"ACME_CEMENT": config})
        self.assertEqual(raw_data_columns.resolve_spv_columns(mapping, "ACME_CEMENT"),
                         raw_data_columns.resolve_spv_columns(mapping, "ULTRATECH"))
        live = raw_data_columns.LIVE_24_HRS_BMS_DATA_COLUMNS
        self.assertTrue(raw_data_columns.resolve_spv_columns(live, "acme_cement"))


class VehicleDashboardNamesTests(SimpleTestCase):
    def test_it_sends_the_same_live_data_name_as_the_other_pages(self):
        from dashboard.views.vehicle_dashboard import _twins_params
        for key in ("ULTRATECH", "NAGPUR", "MBMT", "JINDAL_STEEL_CEMENT"):
            self.assertEqual(_twins_params(key), (reg.SPV_VENDOR_MAP[key], reg.twins_spv_for(key)))


class VendorSuggestionTests(SimpleTestCase):
    def test_only_vendors_that_return_records_are_suggested(self):
        def reply(url, params=None, **kwargs):
            data = [{"x": 1}] if params["vendor"] == "eka" and "distance" in url else []
            return mock.Mock(status_code=200, json=mock.Mock(return_value={"data": data, "vehicles": {}}))
        with mock.patch.object(check.requests, "get", side_effect=reply):
            self.assertEqual(check.suggest_vendors("ACME", "acme", "qucev"), ["eka"])

    def test_it_is_only_asked_for_when_the_vendor_was_refused(self):
        self.assertTrue(check.vendor_refused([{"detail": "Vendor not accepted yet."}]))
        self.assertFalse(check.vendor_refused([{"detail": "Project name not accepted yet."}, {"detail": "Has data."}]))


@override_settings(MIDDLEWARE=[m for m in settings.MIDDLEWARE if not m.endswith("ProjectRBACMiddleware")])
class SettingsStepTests(TestCase):
    def test_the_step_shows_the_boxes_and_the_pages_that_use_them(self):
        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        url = self.client.get(reverse("dashboard:project_onboarding"), follow=True).request["PATH_INFO"]
        page = self.client.get(url + "?new=1")
        for text in ('data-role="settings"', 'name="alerts_vendor"', 'name="raw_columns_like"',
                     "Used by: DTC Alerts, DTC Guide", 'name="voltage_over"'):
            self.assertContains(page, text)
        self.assertEqual(page.context["steps"][2], "Vendors and settings")


@override_settings(MIDDLEWARE=[m for m in settings.MIDDLEWARE if not m.endswith("ProjectRBACMiddleware")])
class SuggestionButtonTests(TestCase):
    def test_a_refused_vendor_gets_a_working_one_offered_in_the_wizard_only(self):
        import json
        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        url = self.client.get(reverse("dashboard:project_onboarding"), follow=True).request["PATH_INFO"]

        def reply(url_, params=None, **kwargs):
            if params.get("vendor") == "zzzvendor":
                return mock.Mock(status_code=400, json=mock.Mock(return_value={"detail": "vendor 'zzzvendor' is not supported"}))
            data = [{"x": 1}] if params.get("vendor") == "eka" and "distance" in url_ else []
            return mock.Mock(status_code=200, json=mock.Mock(return_value={"data": data, "vehicles": {}}))

        def run(action, **extra):
            with mock.patch.object(check.requests, "get", side_effect=reply):
                response = self.client.post(url, {"action": action, "name": "Acme", "vendor": "zzzvendor",
                                                  "key": "NAGPUR", **extra}, follow=True,
                                            headers={"X-Requested-With": "fetch"})
                lines = b"".join(response.streaming_content).decode().splitlines()     # read while the mock is on
            return json.loads(lines[-1])["html"]

        wizard = run("check_form")
        self.assertIn('data-use-vendor="eka"', wizard)
        self.assertIn("refused the vendor <b>zzzvendor</b>", wizard)
        listing = run("check_project", vendor="")          # an existing project: nothing to apply it to
        self.assertNotIn("data-use-vendor", listing)
