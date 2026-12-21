import re
from datetime import date
from unittest import mock

from django.test import SimpleTestCase, TestCase

from dashboard.spv_registry import project_code_for
from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionLog,
    InterventionIdCounter,
    InterventionStatusChange,
    format_issue_id,
    vehicle_suffix,
)

ID_RE = re.compile(r"^BIL-[A-Z]{3}-[A-Z0-9]{4}-\d{5,}$")


def new_log(**kw):
    defaults = dict(issue_reported_date=date(2026, 12, 9), vehicle_number="MH04LY9710",
                    severity="high", depot="NAGPUR", alarm_type="temperature")
    defaults.update(kw)
    return BatteryInterventionLog.objects.create(**defaults)


class PieceTests(SimpleTestCase):
    def test_project_codes(self):
        expected = {"ULTRATECH": "ULT", "NAGPUR": "NGP", "MBMT": "MBM", "UMT": "UMT", "VECV": "VEC",
                    "STAR_CEMENT": "STC", "JM_BAXI": "JMB", "GTI": "GTI", "JINDAL_STEEL_CEMENT": "JSC"}
        for name, code in expected.items():
            self.assertEqual(project_code_for(name), code)
        self.assertEqual(project_code_for("star cement"), "STC")
        self.assertEqual(project_code_for("nagpur"), "NGP")
        for blank in ("", None, "  ", "Somewhere new"):
            self.assertEqual(project_code_for(blank), "GEN")

    def test_vehicle_suffix(self):
        self.assertEqual(vehicle_suffix("MH04LY9710"), "9710")
        self.assertEqual(vehicle_suffix("mh 04 ly-3028"), "3028")
        self.assertEqual(vehicle_suffix("12"), "0012")
        self.assertEqual(vehicle_suffix(""), "0000")
        self.assertEqual(vehicle_suffix(None), "0000")

    def test_format(self):
        self.assertEqual(format_issue_id("NAGPUR", "MH04LY9710", 2678), "BIL-NGP-9710-02678")
        self.assertEqual(format_issue_id("NAGPUR", "MH04LY9710", 123456), "BIL-NGP-9710-123456")


class IssueIdTests(TestCase):
    def test_first_new_log_gets_2678_then_counts_up(self):
        a, b = new_log(), new_log(vehicle_number="MH40DC0340", depot="ULTRATECH")
        self.assertEqual(a.issue_id, "BIL-NGP-9710-02678")
        self.assertEqual(b.issue_id, "BIL-ULT-0340-02679")

    def test_numbers_are_never_reused_after_a_delete(self):
        a = new_log()
        # raw delete: the cascade to related tables isn't what is being tested here
        InterventionStatusChange.objects.filter(log=a).delete()
        BatteryInterventionLog._base_manager.filter(pk=a.pk)._raw_delete("default")
        self.assertTrue(new_log().issue_id.endswith("-02679"))

    def test_saving_again_keeps_the_id(self):
        log = new_log()
        original = log.issue_id
        log.vehicle_number = "MH12AB0001"
        log.depot = "MBMT"
        log.save()
        log.refresh_from_db()
        self.assertEqual(log.issue_id, original)
        self.assertEqual(InterventionIdCounter.objects.get().last_value, 2678)

    def test_existing_six_character_ids_are_left_alone(self):
        old = BatteryInterventionLog(issue_reported_date=date(2026, 1, 1), vehicle_number="MH01AA1111",
                                     severity="low", depot="MBMT", issue_id="A1B2C3")
        old.save()
        old.refresh_from_db()
        self.assertEqual(old.issue_id, "A1B2C3")
        self.assertFalse(InterventionIdCounter.objects.exists())

    def test_blank_project_uses_gen_and_ids_match_the_pattern(self):
        log = new_log(depot="", project_depot=None)
        self.assertTrue(ID_RE.match(log.issue_id), log.issue_id)
        self.assertIn("-GEN-", log.issue_id)

    def test_a_failed_save_does_not_use_up_a_number(self):
        InterventionIdCounter.objects.create(pk=1)  # as seeded by the migration
        with mock.patch.object(BatteryInterventionLog, "_save_log", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                new_log()
        self.assertEqual(InterventionIdCounter.objects.get().last_value, 2677)
        self.assertTrue(new_log().issue_id.endswith("-02678"))
