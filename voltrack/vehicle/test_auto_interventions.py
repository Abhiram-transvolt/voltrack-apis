from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from vehicle.management.commands import generate_auto_battery_interventions as gen
from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionLog,
    InterventionDetectionRule,
)

DAY = date(2026, 12, 6)
REG = "MH04LY9710"


def temp_rows(peak=44.0, days=3, reg=REG):
    return [
        {"registration_number": reg, "dt": (DAY - timedelta(days=i)).isoformat(),
         "status": "SEVERE", "max_temperature": peak, "spv": "ultratech"}
        for i in range(days)
    ]


def run_scan(temp=None, jump=None, volt=None, soc=None):
    data = {"high-temperature": temp or [], "soc-jump-drop": jump or [],
            "voltage-differential": volt or [], "soc-imbalance": soc or []}
    out = StringIO()
    with mock.patch.object(gen, "SPV_VENDOR_MAP", {"ultratech": "eka"}), \
            mock.patch.object(gen, "_fetch_all", side_effect=lambda ep, *a, **k: data[ep]):
        call_command("generate_auto_battery_interventions", start=DAY.isoformat(), end=DAY.isoformat(),
                     skip_email=True, stdout=out)
    return out.getvalue()


def make_log(**kw):
    defaults = dict(issue_reported_date=DAY - timedelta(days=10), vehicle_number=REG, severity="high",
                    depot="ultratech", status="open", alarm_type="temperature_overheating")
    defaults.update(kw)
    return BatteryInterventionLog.objects.create(**defaults)


class SeverityTests(SimpleTestCase):
    def test_temperature_scales_with_the_reading(self):
        hot = {"daily": {DAY: (55.0, None, None)}}
        warm = {"daily": {DAY: (41.0, None, None)}}
        self.assertEqual(gen._severity_for(gen.ALARM_TEMPERATURE, hot)[0], "critical")
        sev, reason = gen._severity_for(gen.ALARM_TEMPERATURE, warm)
        self.assertEqual(sev, "high")
        self.assertIn("41", reason)

    def test_other_alarms_scale_too(self):
        self.assertEqual(gen._severity_for(gen.ALARM_JUMP_DROP, {"events": [{}] * 6})[0], "high")
        self.assertEqual(gen._severity_for(gen.ALARM_JUMP_DROP, {"events": [{}] * 20})[0], "critical")
        volt = lambda d: {"daily": {DAY: ("A", d, None, None)}}  # noqa: E731
        self.assertEqual(gen._severity_for(gen.ALARM_VOLTAGE_IMBALANCE, volt(0.06))[0], "high")
        self.assertEqual(gen._severity_for(gen.ALARM_VOLTAGE_IMBALANCE, volt(0.3))[0], "critical")
        soc = lambda d: {"daily": {DAY: {"soc_pack_diff": d}}}  # noqa: E731
        self.assertEqual(gen._severity_for(gen.ALARM_SOC_IMBALANCE, soc(12))[0], "high")
        self.assertEqual(gen._severity_for(gen.ALARM_SOC_IMBALANCE, soc(35))[0], "critical")


class ConfigurableDetectionTests(SimpleTestCase):
    def test_window_and_thresholds_are_parameters(self):
        rows = temp_rows(days=2)
        self.assertEqual(gen._detect_high_temperature(rows, DAY), {})
        self.assertIn(REG, gen._detect_high_temperature(rows, DAY, window_days=2))

        events = [{"registration_number": REG, "event_type": "jump", "spv": "u"}] * 4
        self.assertEqual(gen._detect_jump_drop(events, DAY), {})
        self.assertIn(REG, gen._detect_jump_drop(events, DAY, threshold=3))

        volt = [{"registration_number": REG, "dt": (DAY - timedelta(days=i)).isoformat(),
                 "pack_a_diff": 0.08, "spv": "u"} for i in range(3)]
        self.assertIn(REG, gen._detect_voltage_imbalance(volt, DAY))
        self.assertEqual(gen._detect_voltage_imbalance(volt, DAY, diff_threshold=0.1), {})


class AutoScanTests(TestCase):
    def test_log_records_source_window_evidence_and_rule(self):
        InterventionDetectionRule.objects.create(window_days=3, top_n_per_alarm=7)
        run_scan(temp=temp_rows(peak=44.0))
        log = BatteryInterventionLog.objects.get(vehicle_number=REG)
        self.assertEqual(log.source, "auto")
        self.assertEqual(log.severity, "high")
        self.assertEqual(log.detection_window_start, DAY - timedelta(days=2))
        self.assertEqual(log.detection_window_end, DAY)
        self.assertEqual(log.evidence["rule"]["top_n_per_alarm"], 7)
        self.assertEqual(log.evidence["worst_reading"], 44.0)
        self.assertEqual(len(log.evidence["days_breached"]), 3)
        self.assertIn("below the critical level", log.evidence["severity_reason"])

    def test_hotter_vehicle_is_critical(self):
        run_scan(temp=temp_rows(peak=58.0))
        self.assertEqual(BatteryInterventionLog.objects.get().severity, "critical")

    def test_rule_edit_changes_detection(self):
        InterventionDetectionRule.objects.create(window_days=2)
        run_scan(temp=temp_rows(days=2))
        self.assertEqual(BatteryInterventionLog.objects.filter(source="auto").count(), 1)

    def test_a_log_saved_under_the_old_name_still_blocks_an_auto_duplicate(self):
        make_log(alarm_type="temperature", vehicle_number="MH 04 LY 9710")
        run_scan(temp=temp_rows())
        self.assertEqual(BatteryInterventionLog.objects.count(), 1)

    def test_resolved_manual_log_does_not_block(self):
        make_log(alarm_type="temperature", status="closed",
                 issue_resolved_date=DAY - timedelta(days=60))
        run_scan(temp=temp_rows())
        self.assertEqual(BatteryInterventionLog.objects.filter(source="auto").count(), 1)

    def test_recurrence_is_linked_and_the_earlier_fix_marked_ineffective(self):
        earlier = make_log(status="resolved", issue_resolved_date=DAY - timedelta(days=3),
                           effectiveness_check="pending")
        run_scan(temp=temp_rows())
        new = BatteryInterventionLog.objects.get(source="auto")
        self.assertEqual(new.recurrence_of_id, earlier.pk)
        earlier.refresh_from_db()
        self.assertEqual(earlier.effectiveness_check, "ineffective")
        self.assertIn(new.issue_id, earlier.remarks)

    def test_old_fix_is_not_linked(self):
        make_log(status="closed", issue_resolved_date=DAY - timedelta(days=90))
        run_scan(temp=temp_rows())
        self.assertIsNone(BatteryInterventionLog.objects.get(source="auto").recurrence_of)

    def test_vehicles_missing_from_the_master_are_reported(self):
        out = run_scan(temp=temp_rows())
        self.assertIn("not in the vehicle master", out)
        self.assertIn(REG, out)


class AutoCloseTests(TestCase):
    def _resolved(self, **kw):
        log = make_log(status="resolved", **kw)
        BatteryInterventionLog.objects.filter(pk=log.pk).update(
            resolved_at=timezone.now() - timedelta(days=30))
        return log

    def run_close(self):
        call_command("close_stale_resolved_interventions", stdout=StringIO())

    def test_closes_after_the_review_date_has_passed(self):
        log = self._resolved(effectiveness_review_date=timezone.localdate() - timedelta(days=1))
        self.run_close()
        log.refresh_from_db()
        self.assertEqual(log.status, "closed")

    def test_waits_for_the_effectiveness_review(self):
        log = self._resolved(effectiveness_review_date=timezone.localdate() + timedelta(days=2))
        self.run_close()
        log.refresh_from_db()
        self.assertEqual(log.status, "resolved")

    def test_never_closes_an_ineffective_fix(self):
        log = self._resolved(effectiveness_check="ineffective")
        self.run_close()
        log.refresh_from_db()
        self.assertEqual(log.status, "resolved")


class HeadlineTests(SimpleTestCase):
    START = date(2026, 12, 4)

    def headline(self, alarm, detail, start=None, end=DAY):
        return gen._issue_text(alarm, REG, start or self.START, end, detail)

    def test_temperature_headline(self):
        daily = {DAY - timedelta(days=i): (t, None, None) for i, t in enumerate([52.4, 48.0, 44.1])}
        self.assertEqual(
            self.headline(gen.ALARM_TEMPERATURE, {"daily": daily}),
            "MH04LY9710 · Temperature/Overheating · peak 52.4°C, 3 days running (4–6 Dec)",
        )

    def test_jump_drop_headline_counts_jumps_and_drops(self):
        events = [{"event_type": "jump", "soc_change": "12"}] * 4 + [{"event_type": "drop", "soc_change": -31}] * 2
        self.assertEqual(
            self.headline(gen.ALARM_JUMP_DROP, {"events": events}),
            "MH04LY9710 · SOC Jumps/Drops · 6 jump/drop events (4 jumps, 2 drops), largest 31% (4–6 Dec)",
        )

    def test_voltage_headline_names_the_worst_pack(self):
        daily = {DAY: ("A", 0.061, None, None), DAY - timedelta(days=1): ("C", 0.0824, None, None)}
        self.assertIn("pack C 0.082V apart, 2 days running", self.headline(gen.ALARM_VOLTAGE_IMBALANCE, {"daily": daily}))

    def test_soc_imbalance_headline(self):
        daily = {DAY: {"soc_pack_diff": "18", "max_imbalance_pack": "b"}}
        self.assertIn("pack B 18% SOC apart, 1 day running",
                      self.headline(gen.ALARM_SOC_IMBALANCE, {"daily": daily}))

    def test_date_ranges(self):
        self.assertEqual(gen._short_date_range(date(2026, 11, 30), date(2026, 12, 2)), "30 Nov – 2 Dec")
        self.assertEqual(gen._short_date_range(DAY, DAY), "6 Dec")

    def test_missing_readings_do_not_break_the_headline(self):
        self.assertIn("3 days running", self.headline(
            gen.ALARM_TEMPERATURE, {"daily": {DAY - timedelta(days=i): (None, None, None) for i in range(3)}}))
        self.assertIn("6 jump/drop", self.headline(gen.ALARM_JUMP_DROP, {"events": [{"event_type": "jump"}] * 6}))

    def test_no_auto_generated_prefix_and_alarm_label_fallbacks(self):
        from vehicle.service.intervention_rules import alarm_label
        self.assertEqual(alarm_label("temperature_overheating"), "Temperature/Overheating")
        self.assertEqual(alarm_label("Some New_alarm"), "Some New_alarm")   # free text is shown as typed
        self.assertEqual(alarm_label(None), "")


class HeadlineStoredTests(TestCase):
    def test_scan_stores_the_headline_as_the_issue(self):
        run_scan(temp=temp_rows(peak=44.0))
        issue = BatteryInterventionLog.objects.get().issue
        self.assertTrue(issue.startswith("MH04LY9710 · Temperature/Overheating · peak 44.0°C, 3 days running"))
        self.assertNotIn("Auto-generated", issue)
