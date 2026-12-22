"""Onboarding a project must need one entry in dashboard/spv_registry.py and nothing else."""
import re
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from dashboard import spv_registry as reg
from dashboard.views.dashboard import project_cards

BASE = Path(__file__).resolve().parents[2]
NAMES = "ULTRATECH|NAGPUR|MBMT|UMT|VECV|STAR_CEMENT|JM_BAXI|GTI|JINDAL_STEEL_CEMENT"

NEW = reg.SpvConfig(vendor="newvendor", soh_vendor="newvendor", code="NEW", fleet_size=7,
                    features=frozenset({"globaltracker"}), tracker_spv="NEW_FLEET", voltage_limits=(800, 500))


class OnboardingTests(SimpleTestCase):
    def test_a_new_entry_appears_on_the_home_page(self):
        with mock.patch.dict(reg.SPV_REGISTRY, {"NEW_FLEET": NEW}), \
                mock.patch.dict("dashboard.project_routing.VENDOR_SPV_LIST", {"NEW_FLEET": ["newvendor"]}):
            cards = project_cards({"active_vehicle_counts": {"NEW_FLEET": 3},
                                   "total_vehicle_counts": {"NEW_FLEET": 7}})
        card = cards[-1]
        self.assertEqual((card["key"], card["slug"], card["title"], card["has_soh"]),
                         ("NEW_FLEET", "new-fleet", "New Fleet", False))
        html = render_to_string("dashboard/partials/_project_card.html", {"card": card})
        self.assertIn("New Fleet", html)
        self.assertIn(">3</span>", html)
        self.assertIn("Coming", html)           # no SOH feed yet
        self.assertIn('href="/new-fleet/', html)

    def test_a_new_entry_gets_its_vendor_tracker_and_limits(self):
        from alarms.views.over_and_under_voltage import get_voltage_thresholds
        from globaltracker.views import _project_to_twins, _tracker_menu
        with mock.patch.dict(reg.SPV_REGISTRY, {"NEW_FLEET": NEW}):
            self.assertEqual(get_voltage_thresholds("NEW_FLEET"), {"over_threshold": 800, "under_threshold": 500})
            self.assertEqual(_project_to_twins()["NEW_FLEET"], ("newvendor", "NEW_FLEET"))
            self.assertEqual(_tracker_menu()[-1]["spv"], "NEW_FLEET")

    def test_home_page_order_and_card_states(self):
        context = {"average_soh_values": {"MBMT": 96.4}, "stale_since": {"average_soh_values": {"MBMT": "yesterday"}}}
        cards = {c["key"]: c for c in project_cards(context)}
        self.assertEqual([c["title"] for c in project_cards(context)],
                         ["Ultratech", "MBMT", "UMT", "Nagpur", "VECV", "Star Cement", "JM Baxi",
                          "Jindal Steel Cement", "GTI"])
        show = lambda key: render_to_string("dashboard/partials/_project_card.html", {"card": cards[key]})
        self.assertIn("96.4%", show("MBMT"))
        self.assertIn("Last updated yesterday", show("MBMT"))
        self.assertNotIn("Coming", show("UMT"))        # has SOH, just no value yet
        self.assertIn("Coming", show("VECV"))

    def test_no_project_list_is_written_out_outside_the_registry(self):
        """A literal set/list of two or more project names means someone has to remember it next time."""
        literal = re.compile(r"[\[{(]\s*(['\"])(?:%s)\1\s*(?:,\s*(['\"])(?:%s)\2\s*)+,?\s*[\]})]" % (NAMES, NAMES))
        offenders = []
        for path in BASE.rglob("*.py"):
            relative = path.relative_to(BASE).as_posix()
            if re.search(r"(^|/)(tests?|migrations|venv|\.venv)(/|$)|test_|tests\.py$|spv_registry\.py$", relative):
                continue
            if literal.search(path.read_text(encoding="utf-8", errors="ignore")):
                offenders.append(relative)
        self.assertEqual(offenders, [])


class JindalUpstreamValuesTests(SimpleTestCase):
    def test_jindal_sends_its_own_spv_and_vendor(self):
        config = reg.SPV_REGISTRY["JINDAL_STEEL_CEMENT"]
        self.assertEqual((config.vendor, config.soc_jumps_vendor), ("qucev", "qucev"))
        self.assertEqual(reg.twins_spv_for("JINDAL_STEEL_CEMENT"), "JINDAL_STEEL_CEMENT")
        self.assertEqual(reg.twins_spv_for("MBMT"), "mbmt")

    def test_only_jindal_says_temperature_is_not_reported(self):
        self.assertEqual({key for key, config in reg.SPV_REGISTRY.items() if not config.temperature_reported},
                         {"JINDAL_STEEL_CEMENT"})

    def test_home_card_explains_missing_temperature_like_battery_health(self):
        from django.template.loader import render_to_string
        card = {"key": "X", "slug": "x", "title": "X", "color": "indigo", "side_label": "X", "soon": {},
                "temperature": {}, "has_soh": False}
        for reported, shown in ((False, True), (True, False)):
            html = render_to_string("dashboard/partials/_project_card.html",
                                    {"card": {**card, "has_temperature": reported}})
            self.assertEqual("Temperature is not reported for this fleet yet" in html, shown)

    def test_jindal_temperature_pages_say_coming_soon_but_motor_temperature_stays(self):
        from dashboard import coming_soon
        soon = reg.SPV_REGISTRY["JINDAL_STEEL_CEMENT"].coming_soon
        self.assertLessEqual(soon, set(coming_soon.PAGES))
        self.assertIn("high_temp", soon)
        self.assertFalse({"motor_temp_time", "motor_temp_fleet"} & soon)
