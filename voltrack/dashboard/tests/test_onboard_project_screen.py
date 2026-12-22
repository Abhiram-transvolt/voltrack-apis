import json
import io
import threading
from importlib import import_module
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from dashboard import spv_registry as reg
from dashboard.models import Depot, GroupAccess, OnboardedProject, Project, Vehicle
from dashboard.services import project_onboarding as onboarding

NO_RBAC = [m for m in settings.MIDDLEWARE if not m.endswith("ProjectRBACMiddleware")]
FORM = {"action": "save", "name": "Acme Cement", "code": "acm", "vendor": "Intangles", "fleet_size": "3",
        "color": "teal", "features": ["soh", "dtc", "globaltracker", "raw_data_dump"],
        "raw_columns_like": "ULTRATECH"}


@override_settings(MIDDLEWARE=NO_RBAC)
class OnboardProjectScreenTests(TestCase):
    def setUp(self):
        self.addCleanup(reg.set_added_projects, {})
        self.user = User.objects.create_superuser("boss", "boss@example.com", "x")
        self.client.force_login(self.user)
        self.access = GroupAccess.objects.create(group=Group.objects.create(name="Ops"))
        # The app puts the project prefix on the address, as it does for every page.
        self.url = self.client.get(reverse("dashboard:project_onboarding"), follow=True).request["PATH_INFO"]

    def add(self, **changes):
        data = {**FORM, "groups": [str(self.access.pk)], "depots": "North\nSouth",
                "vehicles": "cg04 ab 1234\nCG04AB5678", **changes}
        return self.client.post(self.url, data, follow=True)

    def test_adding_a_project_does_the_whole_setup(self):
        response = self.add()
        self.assertContains(response, "ACME_CEMENT added. 2 vehicle(s) added.")
        self.assertEqual([p.name for p in self.access.projects.all()], ["ACME_CEMENT"])
        self.assertEqual(Depot.objects.filter(project__name="ACME_CEMENT").count(), 2)
        self.assertEqual(sorted(Vehicle.objects.values_list("registration_number", flat=True)),
                         ["CG04AB1234", "CG04AB5678"])
        config = reg.config_for("ACME_CEMENT")
        self.assertEqual((config.vendor, config.code, config.fleet_size), ("intangles", "ACM", 3))

    def test_the_rest_of_the_app_sees_the_new_project(self):
        from dashboard.project_routing import normalize_project_code
        from dashboard.services import raw_data_service
        from dashboard.services.dashboard_cache_service import TOTAL_VEHICLE_COUNTS
        from dashboard.views.dashboard import project_cards
        from globaltracker.views import _tracker_menu

        self.add()
        self.assertEqual(normalize_project_code("acme-cement"), "ACME_CEMENT")
        self.assertEqual(reg.VENDOR_SPV_LIST["ACME_CEMENT"], ["intangles"])
        self.assertEqual(reg.project_code_for("ACME_CEMENT"), "ACM")
        self.assertEqual(TOTAL_VEHICLE_COUNTS["ACME_CEMENT"], 3)
        self.assertIn("acme_cement", raw_data_service.SPVS)
        vehicle_alerts = import_module("vehicle.views.vehicle_alerts")
        self.assertNotIn("ACME_CEMENT", vehicle_alerts.NO_DATA_PROJECTS)
        self.assertEqual(_tracker_menu()[-1]["spv"], "ACME_CEMENT")
        card = project_cards({})[-1]
        self.assertIn("ACME", str(card).upper())

    def test_a_saved_project_is_loaded_by_a_process_that_has_not_seen_it(self):
        self.add()
        reg.set_added_projects({})
        self.assertIsNone(reg.config_for("ACME_CEMENT"))
        onboarding.refresh_projects(force=True)
        self.assertEqual(reg.config_for("ACME_CEMENT").vendor, "intangles")

    def test_bad_or_taken_values_are_refused(self):
        for changes, message in [
                ({"name": "Nagpur"}, "NAGPUR already exists."),
                ({"name": "battery"}, "already used by a page address"),
                ({"code": "NGP"}, "NGP is already used."),
                ({"vendor": "a b&spv=x"}, "Enter the vendor exactly"),
                ({"fleet_size": "²"}, "Enter a whole number")]:
            self.assertContains(self.add(**changes), message)
        self.assertFalse(OnboardedProject.objects.exists())

    def test_edit_keeps_name_and_remove_keeps_vehicles(self):
        self.add()
        self.client.post(self.url + "?edit=ACME_CEMENT", {**FORM, "fleet_size": "9"})
        self.assertEqual(reg.config_for("ACME_CEMENT").fleet_size, 9)
        self.client.post(self.url, {"action": "remove", "key": "ACME_CEMENT"})
        self.assertIsNone(reg.config_for("ACME_CEMENT"))
        self.assertNotIn("ACME_CEMENT", reg.VENDOR_SPV_LIST)
        self.assertFalse(Project.objects.get(name="ACME_CEMENT").is_active)
        self.assertEqual(Vehicle.objects.count(), 2)

    def test_built_in_projects_cannot_be_changed(self):
        self.client.post(self.url, {"action": "remove", "key": "NAGPUR"})
        self.assertIsNotNone(reg.config_for("NAGPUR"))
        reg.set_added_projects({"NAGPUR": onboarding.build_config({"key": "NAGPUR", "vendor": "x", "code": "XXX"})})
        self.assertEqual(reg.config_for("NAGPUR").vendor, "eka")

    def test_a_built_in_project_can_be_set_up_without_changing_it(self):
        before = reg.config_for("JINDAL_STEEL_CEMENT")
        self.client.post(self.url + "?setup=JINDAL_STEEL_CEMENT", {
            "action": "setup", "groups": [str(self.access.pk)], "depots": "Plant", "vehicles": "CG04XY0001"},
            follow=True)
        self.assertEqual([p.name for p in self.access.projects.all()], ["JINDAL_STEEL_CEMENT"])
        self.assertEqual(Vehicle.objects.get().project_name, "JINDAL_STEEL_CEMENT")
        self.assertEqual(reg.config_for("JINDAL_STEEL_CEMENT"), before)
        self.assertFalse(OnboardedProject.objects.exists())

    def test_only_superusers_can_use_it(self):
        self.client.force_login(User.objects.create_user("viewer", password="x"))
        self.assertEqual(self.client.post(self.url, FORM, follow=True).status_code, 200)
        self.assertFalse(OnboardedProject.objects.exists())

    def check(self, replies):
        def reply(url, **kwargs):
            status, body = replies(url)
            return mock.Mock(status_code=status, json=mock.Mock(return_value=body))
        with mock.patch("dashboard.services.project_data_check.requests.get", side_effect=reply):
            response = self.client.post(self.url, {**FORM, "action": "check_form"}, follow=True)
        return {item["page"]: item for item in response.context["check"]}, response

    def test_the_data_check_answers_by_page_without_naming_apis(self):
        pages, response = self.check(lambda url: (400, {"detail": "vendor 'qucev' is not supported"}))
        self.assertEqual(pages["Fleet Mileage"]["status"], "rejected")
        self.assertEqual(pages["Fleet Mileage"]["detail"], "Vendor not accepted yet.")
        for api_name in ("analytics/", "raw-parsed", "fetch_", "daily-distance"):
            self.assertNotContains(response, api_name)
        self.assertFalse(OnboardedProject.objects.exists())

    def test_a_page_with_only_some_of_its_data_says_which_part(self):
        pages, _ = self.check(lambda url: (200, {"vehicles": {"V1": [1]}}) if "twins" in url
                              else (400, {"detail": "spv 'ACME_CEMENT' is not supported"}))
        temperature = pages["Temperature & SOC vs Time"]
        self.assertEqual(temperature["status"], "partial")
        self.assertEqual(temperature["detail"], "Today: has data; Past dates: project name not accepted yet.")
        self.assertEqual(pages["Live Tracker"]["status"], "data")
        self.assertNotIn("not ticked", pages["Voltage Differential report"]["detail"])      # ticked from the check step

    def test_the_vehicle_number_typed_in_is_the_one_asked_about(self):
        reply = mock.Mock(status_code=200, json=mock.Mock(return_value={"data": []}))
        with mock.patch("dashboard.services.project_data_check.requests.get", return_value=reply) as get:
            self.client.post(self.url, {"action": "check_project", "key": "NAGPUR",
                                        "check_vehicle": "mh40 ab 1234"}, follow=True)
        asked = {call.kwargs["params"].get("registration_number") for call in get.call_args_list}
        self.assertEqual(asked, {None, "MH40AB1234"})

    def test_something_that_is_not_a_vehicle_number_asks_nothing(self):
        with mock.patch("dashboard.services.project_data_check.requests.get") as get:
            response = self.client.post(self.url, {"action": "check_project", "key": "NAGPUR",
                                                   "check_vehicle": "x&spv=MBMT"}, follow=True)
        self.assertContains(response, "does not look like a vehicle number")
        get.assert_not_called()

    def test_the_list_and_the_step_form_are_separate_screens(self):
        listing = self.client.get(self.url)
        self.assertContains(listing, "?new=1")
        self.assertNotContains(listing, 'id="wizard"')
        form = self.client.get(self.url + "?new=1")
        for panel in range(1, 7):
            self.assertContains(form, f'data-panel="{panel}"')
        self.assertNotContains(form, "Vehicle number for <b>Check data</b>")

    def test_a_refused_save_opens_the_step_with_the_mistake(self):
        self.assertEqual(self.add(code="NGP", step="5").context["step"], 1)
        response = self.add(energy_target="lots", step="5")
        self.assertEqual(response.context["step"], 3)
        self.assertContains(response, "North\nSouth")      # nothing typed is lost

    def test_a_new_form_starts_with_helpful_values(self):
        self.user.groups.add(self.access.group)
        response = self.client.get(self.url + "?new=1")
        self.assertEqual(response.context["selected_groups"], [str(self.access.pk)])
        self.assertNotIn(response.context["form"]["color"], {c.color for c in reg.SPV_REGISTRY.values()})
        self.assertIn("intangles", response.context["vendors"])
        self.assertIn("NGP", response.context["used_codes"])

    def test_the_vehicle_list_gives_the_count_and_the_vehicle_to_check_with(self):
        self.add(fleet_size="")
        self.assertEqual(reg.config_for("ACME_CEMENT").fleet_size, 2)
        reply = mock.Mock(status_code=200, json=mock.Mock(return_value={"data": []}))
        with mock.patch("dashboard.services.project_data_check.requests.get", return_value=reply) as get:
            self.client.post(self.url, {**FORM, "name": "Other Co", "action": "check_form",
                                        "vehicles": "mh12 cd 5678"}, follow=True)
        self.assertIn("MH12CD5678", {c.kwargs["params"].get("registration_number") for c in get.call_args_list})

    def test_an_excel_or_csv_list_gives_the_vehicle_numbers(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["Sr", "Vehicle Number", "Depot code"])
        sheet.append([1, "cg04 ab 1234", "DEPOT01"])
        sheet.append([2, "CG04AB5678", "DEPOT02"])
        sheet.append([3, "CG04AB1234", "DEPOT03"])
        data = io.BytesIO()
        book.save(data)
        for name, content in [("list.xlsx", data.getvalue()), ("list.csv", b"cg04ab1234,CG04AB5678\n")]:
            reply = self.client.post(self.url, {"action": "read_file", "file": SimpleUploadedFile(name, content)},
                                     follow=True).json()
            self.assertEqual(reply, {"numbers": ["CG04AB1234", "CG04AB5678"], "error": ""}, name)
        bad = self.client.post(self.url, {"action": "read_file", "file": SimpleUploadedFile("a.xlsx", b"nope")},
                               follow=True).json()
        self.assertEqual(bad["error"], "The file could not be read.")
        self.assertFalse(Vehicle.objects.exists())

    def test_the_check_on_step_three_returns_only_its_results(self):
        reply = mock.Mock(status_code=200, json=mock.Mock(return_value={"data": [1]}))
        with mock.patch("dashboard.services.project_data_check.requests.get", return_value=reply):
            response = self.client.post(self.url, {**FORM, "features": [], "action": "check_form"}, follow=True,
                                        headers={"X-Requested-With": "fetch"})
            raw = b"".join(response.streaming_content).decode()        # read while the mock is on
        # Progress comes as lines: the page names, one per page as it answers, then the table.
        lines = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(sorted(line["page"] for line in lines[1:-1]), sorted(lines[0]["pages"]))
        table = lines[-1]["html"]
        self.assertIn("data-check-results", table)
        self.assertIn('data-feature="soh"', table)
        self.assertNotIn('id="wizard"', table)
        self.assertNotIn("not ticked", table)

    def test_settings_can_be_copied_and_taken_names_are_known(self):
        response = self.client.get(self.url + "?new=1")
        self.assertEqual(response.context["presets"]["MBMT"]["soh_vendor"], "eka")
        self.assertEqual(response.context["presets"]["MBMT"]["temperature_source"], "unified")
        self.assertTrue({"NAGPUR", "BATTERY"} <= set(response.context["taken_names"]))

    def test_a_slow_service_does_not_hold_the_check(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def reply(url, **kwargs):
            if "low-soc" in url:
                release.wait(10)
            return mock.Mock(status_code=200, json=mock.Mock(return_value={"data": [1]}))

        with mock.patch("dashboard.services.project_data_check.requests.get", side_effect=reply), \
                mock.patch("dashboard.services.project_data_check.DEADLINE", 0.5):
            response = self.client.post(self.url, {"action": "check_project", "key": "NAGPUR"}, follow=True)
        pages = {item["page"]: item for item in response.context["check"]}
        self.assertEqual(pages["Low SOC sessions (report and alarms)"]["detail"],
                         "Took too long to answer; check again.")
        self.assertEqual(pages["Fleet Mileage"]["status"], "data")

    def mark(self, key, pages):
        return self.client.post(f"{self.url}?pages={key}", {"action": "pages", "coming_soon": pages}, follow=True)

    def test_a_page_marked_coming_soon_shows_that_for_that_project_only(self):
        self.mark("JINDAL_STEEL_CEMENT", ["fleet_mileage", "temp_soc", "nonsense"])
        self.assertEqual(reg.config_for("JINDAL_STEEL_CEMENT").coming_soon, {"fleet_mileage", "temp_soc"})
        page = self.client.get("/jindal-steel-cement/battery/fleet-mileage/", follow=True)
        self.assertTemplateUsed(page, "dashboard/coming_soon.html")
        self.assertContains(page, "Fleet Mileage")
        self.assertEqual(
            self.client.get("/jindal-steel-cement/battery/api/temp-vs-soc/", follow=True).status_code, 403)
        from dashboard.coming_soon import is_coming_soon
        self.assertFalse(is_coming_soon("NAGPUR", "fleet_mileage"))

    def test_clearing_the_ticks_brings_a_built_in_project_back_to_normal(self):
        before = reg.config_for("NAGPUR")
        self.mark("NAGPUR", ["soh"])
        reg.set_added_projects({})
        onboarding.refresh_projects(force=True)          # another process loads it from the database
        self.assertEqual(reg.config_for("NAGPUR").coming_soon, {"soh"})
        self.mark("NAGPUR", [])
        self.assertEqual(reg.config_for("NAGPUR"), before)
        self.assertFalse(OnboardedProject.objects.exists())

    def test_an_added_project_keeps_its_coming_soon_pages_and_the_home_card_says_so(self):
        from dashboard.views.dashboard import project_cards
        self.add(coming_soon=["energy"])
        self.assertEqual(reg.config_for("ACME_CEMENT").coming_soon, {"energy"})
        self.assertEqual(project_cards({})[-1]["soon"], {"energy": True})
        self.mark("ACME_CEMENT", ["energy", "soh"])
        config = reg.config_for("ACME_CEMENT")
        self.assertEqual((config.coming_soon, config.vendor), ({"energy", "soh"}, "intangles"))

    def test_every_switchable_page_is_a_real_page(self):
        from dashboard.coming_soon import PAGES
        from dashboard.rbac_pages import PAGE_CODE_BY_VIEW, PAGE_RBAC_ALLOWLIST
        views = {view for _, pages, others in PAGES.values() for view in pages | others}
        self.assertEqual(views - set(PAGE_CODE_BY_VIEW) - PAGE_RBAC_ALLOWLIST, set())
