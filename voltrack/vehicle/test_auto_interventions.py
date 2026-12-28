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


class IssueAndObservationTests(TestCase):
    """The readings that raised the alarm go in the issue; the API's extra context goes in the observation."""

    def test_issue_holds_headline_then_readings(self):
        rows = temp_rows(peak=44.0)
        for r in rows:
            r["max_temp_time"] = f"{r['dt']} 14:02:00.000"
        run_scan(temp=rows)
        lines = BatteryInterventionLog.objects.get().issue.splitlines()
        self.assertTrue(lines[0].startswith("MH04LY9710 · Temperature/Overheating · peak 44.0°C"))
        self.assertEqual(len(lines), 4)
        self.assertIn("max temperature 44.0°C (SEVERE", lines[1])

    def test_temperature_observation_has_session_and_pack_values(self):
        rows = temp_rows(peak=52.0)
        for r in rows:
            r.update(min_temperature=21.0, high_temp_readings_count=40, high_temp_longest_session_min=35.5,
                     high_temp_longest_session_start=f"{r['dt']}T13:10:00",
                     high_temp_longest_session_end=f"{r['dt']}T13:45:30",
                     high_temp_longest_session_status="not_charging",
                     max_temp_pack_b=52.0, max_temp_time_pack_b=f"{r['dt']} 13:30:00.000")
        run_scan(temp=rows)
        obs = BatteryInterventionLog.objects.get().observation
        self.assertEqual(len(obs.splitlines()), 3)
        self.assertIn("min temperature 21°C, 40 high-temperature readings", obs)
        self.assertIn("longest continuous session 35.5 min (13:10–13:45, not charging)", obs)
        self.assertIn("pack-wise: B max 52°C at 13:30", obs)

    def test_jump_drop_observation_has_rate_and_charging(self):
        events = [{"registration_number": REG, "dt": DAY.isoformat(), "event_type": "jump", "spv": "ultratech",
                   "soc_before": 97.0, "soc_after": 100.0, "soc_change": 3.0, "rate_per_minute": 30.0,
                   "time_before": f"{DAY} 23:07:48.000", "time_after": f"{DAY} 23:07:54.000",
                   "time_delta_seconds": 6, "charging_status": "charging" if i % 2 else None}
                  for i in range(6)]
        run_scan(jump=events)
        obs = BatteryInterventionLog.objects.get().observation
        self.assertIn("Charging status: charging ×3, unknown ×3", obs)
        self.assertIn("23:07:48.000 → 23:07:54: jump, rate 30%/min, over 6s, charging", obs)

    def test_voltage_and_soc_observation(self):
        volt = [{"registration_number": REG, "dt": (DAY - timedelta(days=i)).isoformat(), "spv": "ultratech",
                 "pack_a_diff": 0.19, "pack_a_max_cell_volt": 3.59, "pack_a_min_cell_volt": 3.4,
                 "max_imbalance_pack": "a", "high_diff_count": 1006.0, "high_diff_longest_session_min": 110.0,
                 "high_diff_longest_session_status": "not_charging"} for i in range(3)]
        soc = [{"registration_number": REG, "dt": (DAY - timedelta(days=i)).isoformat(), "spv": "ultratech",
                "status": "IMBALANCED", "soc_pack_diff": 3.0, "pack_a_soc": 91.0, "pack_b_soc": 92.0,
                "pack_c_soc": 94.0, "imbalance_duration_min": 1.67} for i in range(3)]
        run_scan(volt=volt, soc=soc)
        v = BatteryInterventionLog.objects.get(alarm_type=gen.ALARM_VOLTAGE_IMBALANCE).observation
        self.assertIn("pack-wise: A cells 3.4V–3.59V, worst pack per API A, 1006 high-diff readings, "
                      "longest continuous session 110 min (not charging)", v)
        s = BatteryInterventionLog.objects.get(alarm_type=gen.ALARM_SOC_IMBALANCE).observation
        self.assertIn("pack SOC A 91%, B 92%, C 94%, imbalanced for 1.67 min in total", s)

    def test_no_extra_columns_leaves_observation_empty(self):
        run_scan(temp=temp_rows())
        self.assertIsNone(BatteryInterventionLog.objects.get().observation)


class OpenTicketOccurrenceTests(TestCase):
    """A repeat on a ticket that is still open is added to that ticket, not raised as a new one."""

    def test_new_occurrence_is_appended_and_noted_in_history(self):
        log = make_log(observation="Technician checked the coolant.")
        out = run_scan(temp=temp_rows(peak=47.0))
        self.assertEqual(BatteryInterventionLog.objects.count(), 1)
        log.refresh_from_db()
        self.assertTrue(log.observation.startswith("Technician checked the coolant.\n\n"
                                                   "--- New occurrence on 06 Dec 2026 (auto-detected) ---\n"))
        self.assertIn("max temperature 47.0°C (SEVERE", log.observation)
        note = log.status_history.get(note__startswith="Temperature/Overheating recorded on")
        self.assertEqual(note.note, "Temperature/Overheating recorded on 06 Dec 2026 · Auto-generated")
        self.assertEqual((note.from_status, note.to_status, note.changed_by), ("open", "open", None))
        self.assertEqual(log.status, "open")
        self.assertIn("1 added to an open ticket", out)

    def test_rerun_for_the_same_day_does_not_append_twice(self):
        log = make_log()
        run_scan(temp=temp_rows())
        out = run_scan(temp=temp_rows())
        log.refresh_from_db()
        self.assertEqual(log.observation.count("New occurrence on 06 Dec 2026"), 1)
        self.assertEqual(log.status_history.exclude(note="").count(), 1)
        self.assertIn("0 added to an open ticket, 1 skipped", out)

    def test_ticket_raised_the_same_day_is_left_alone(self):
        log = make_log(issue_reported_date=DAY)
        run_scan(temp=temp_rows())
        log.refresh_from_db()
        self.assertIsNone(log.observation)
        self.assertFalse(log.status_history.exclude(note="").exists())

    def test_resolved_ticket_still_gets_a_new_one(self):
        make_log(status="resolved", issue_resolved_date=DAY - timedelta(days=3))
        run_scan(temp=temp_rows())
        self.assertEqual(BatteryInterventionLog.objects.filter(source="auto").count(), 1)


class PriorityTests(TestCase):
    """Automatic tickets get P1 (high), P2 (medium) or P3 (low) from their readings."""

    def _temp(self, session_min):
        rows = temp_rows(peak=45.0)
        for r in rows:
            r["high_temp_longest_session_min"] = session_min
        return rows

    def _volt(self, diff):
        return [{"registration_number": REG, "dt": (DAY - timedelta(days=i)).isoformat(),
                 "spv": "ultratech", "pack_a_diff": diff} for i in range(3)]

    def test_temperature_is_p1_unless_only_short_spikes(self):
        run_scan(temp=self._temp(35.0))
        log = BatteryInterventionLog.objects.get()
        self.assertEqual(log.priority, "p1")
        self.assertIn("35 min", log.evidence["priority_reason"])

    def test_short_temperature_spike_is_p3(self):
        run_scan(temp=self._temp(9.5))
        log = BatteryInterventionLog.objects.get()
        self.assertEqual(log.priority, "p3")
        self.assertIn("short spike", log.evidence["priority_reason"])

    def test_temperature_without_session_data_stays_p1(self):
        run_scan(temp=temp_rows())
        self.assertEqual(BatteryInterventionLog.objects.get().priority, "p1")

    def test_voltage_gap_sets_p2_or_p3(self):
        for n, (diff, expected) in enumerate(((0.26, "p2"), (0.20, "p2"), (0.15, "p3"), (0.07, "p3"))):
            reg = f"MH01AA000{n}"
            run_scan(volt=[dict(r, registration_number=reg) for r in self._volt(diff)])
            self.assertEqual(BatteryInterventionLog.objects.get(vehicle_number=reg).priority, expected, diff)

    def test_soc_alarms_are_p2(self):
        soc = [{"registration_number": REG, "dt": (DAY - timedelta(days=i)).isoformat(), "spv": "ultratech",
                "status": "IMBALANCED", "soc_pack_diff": 5} for i in range(3)]
        jumps = [{"registration_number": "MH01AA0001", "dt": DAY.isoformat(), "event_type": "jump",
                  "spv": "ultratech", "soc_change": 3}] * 6
        run_scan(soc=soc, jump=jumps)
        self.assertEqual(set(BatteryInterventionLog.objects.values_list("priority", flat=True)), {"p2"})

    def test_manual_ticket_has_no_priority_even_after_a_repeat(self):
        log = make_log()
        run_scan(temp=self._temp(40.0))
        log.refresh_from_db()
        self.assertIsNone(log.priority)

    def test_repeat_on_open_ticket_raises_priority_but_never_lowers_it(self):
        log = make_log(priority="p3", source="auto")
        run_scan(temp=self._temp(40.0))
        log.refresh_from_db()
        self.assertEqual(log.priority, "p1")
        self.assertTrue(log.status_history.filter(note__endswith="priority raised to P1").exists())

        high = make_log(vehicle_number="MH01AA0001", priority="p1", source="auto")
        run_scan(temp=[dict(r, registration_number="MH01AA0001", high_temp_longest_session_min=5.0)
                       for r in temp_rows()])
        high.refresh_from_db()
        self.assertEqual(high.priority, "p1")


def scan_day(day, **feeds):
    """Run the scan for one day; each feed is a function(day) -> API rows for that day's window."""
    data = {"high-temperature": [], "soc-jump-drop": [], "voltage-differential": [], "soc-imbalance": []}
    for endpoint, make in feeds.items():
        data[endpoint.replace("_", "-")] = make(day)
    out = StringIO()
    with mock.patch.object(gen, "SPV_VENDOR_MAP", {"ultratech": "eka"}), \
            mock.patch.object(gen, "_fetch_all", side_effect=lambda ep, *a, **k: data[ep]):
        call_command("generate_auto_battery_interventions", start=day.isoformat(), end=day.isoformat(),
                     skip_email=True, stdout=out)
    return out.getvalue()


def hot_window(day, reg=REG, session=30.0):
    return [{"registration_number": reg, "dt": (day - timedelta(days=i)).isoformat(), "status": "SEVERE",
             "max_temperature": 45.0 + i, "high_temp_longest_session_min": session, "spv": "ultratech"}
            for i in range(3)]


class ReviewFixTests(TestCase):
    """Fixes from the PR #28 review."""

    # M1 -------------------------------------------------------------------------------------
    def test_repeat_lists_only_that_days_readings(self):
        log = make_log()
        scan_day(DAY, high_temperature=hot_window)
        log.refresh_from_db()
        self.assertEqual(log.observation.count("max temperature"), 1)
        self.assertIn(f"{DAY.isoformat()}", log.observation)
        self.assertNotIn((DAY - timedelta(days=1)).isoformat() + " ", log.observation)

    def test_long_running_fault_keeps_only_the_newest_blocks(self):
        log = make_log(issue_reported_date=DAY - timedelta(days=40), observation="Engineer: coolant topped up.")
        for n in range(30):
            scan_day(DAY - timedelta(days=29 - n), high_temperature=hot_window)
        log.refresh_from_db()
        self.assertTrue(log.observation.startswith("Engineer: coolant topped up.\n\n--- 23 earlier"))
        self.assertEqual(log.observation.count("--- New occurrence on"), gen.MAX_OCCURRENCE_BLOCKS)
        self.assertIn(f"New occurrence on {DAY:%d %b %Y}", log.observation)
        self.assertLess(len(log.observation), 3000)
        self.assertEqual(log.status_history.exclude(note="").count(), 30)   # every day still on record

    def test_text_typed_after_an_auto_block_is_never_trimmed(self):
        log = make_log(issue_reported_date=DAY - timedelta(days=40))
        first = DAY - timedelta(days=9)
        scan_day(first, high_temperature=hot_window)
        log.refresh_from_db()
        BatteryInterventionLog.objects.filter(pk=log.pk).update(
            observation=log.observation + "\nEngineer: sensor replaced.")
        for n in range(1, 10):
            scan_day(first + timedelta(days=n), high_temperature=hot_window)
        log.refresh_from_db()
        self.assertIn("Engineer: sensor replaced.", log.observation)     # the person's note stays
        self.assertNotIn(f"New occurrence on {first:%d %b %Y}", log.observation)   # the scan's block goes

    def test_an_auto_block_someone_edited_is_kept(self):
        log = make_log(issue_reported_date=DAY - timedelta(days=40))
        first = DAY - timedelta(days=9)
        scan_day(first, high_temperature=hot_window)
        log.refresh_from_db()
        BatteryInterventionLog.objects.filter(pk=log.pk).update(
            observation=log.observation.replace("(SEVERE)", "(SEVERE, confirmed on site)"))
        for n in range(1, 10):
            scan_day(first + timedelta(days=n), high_temperature=hot_window)
        log.refresh_from_db()
        self.assertIn("confirmed on site", log.observation)
        self.assertIn(f"New occurrence on {first:%d %b %Y}", log.observation)

    def test_jump_drop_repeat_lists_only_that_days_events(self):
        def events(day):
            return [{"registration_number": REG, "dt": (day - timedelta(days=i % 3)).isoformat(),
                     "event_type": "jump", "spv": "ultratech", "soc_change": 3,
                     "time_before": f"{day - timedelta(days=i % 3)} 0{i}:00:00.000"} for i in range(9)]
        log = make_log(alarm_type="soc_jump_drop")
        scan_day(DAY, soc_jump_drop=events)
        log.refresh_from_db()
        self.assertIn("3 jump/drop event(s):", log.observation)

    # M2 -------------------------------------------------------------------------------------
    def test_status_history_keeps_real_changes_when_notes_pile_up(self):
        from vehicle.views.battery_intervention_logs import HISTORY_NOTES_SHOWN, _status_history
        log = make_log(issue_reported_date=DAY - timedelta(days=40))
        for n in range(30):
            scan_day(DAY - timedelta(days=29 - n), high_temperature=hot_window)
        rows = _status_history(log, dict(BatteryInterventionLog.STATUS_CHOICES))
        self.assertTrue(any(r["to"] == "Open" and not r["note"] for r in rows))      # "Created as Open"
        self.assertEqual(sum(1 for r in rows if r["note"].startswith("Temperature")), HISTORY_NOTES_SHOWN)
        self.assertEqual(rows[-1]["note"], f"{30 - HISTORY_NOTES_SHOWN} earlier auto-recorded occurrence(s) not shown")

    # L1 -------------------------------------------------------------------------------------
    def test_backfill_before_the_ticket_date_is_not_added(self):
        log = make_log(issue_reported_date=DAY)
        scan_day(DAY - timedelta(days=2), high_temperature=hot_window)
        log.refresh_from_db()
        self.assertIsNone(log.observation)
        self.assertFalse(log.status_history.exclude(note="").exists())

    # L3 -------------------------------------------------------------------------------------
    def test_older_auto_ticket_gets_a_priority_on_its_first_repeat(self):
        log = make_log(source="auto", priority=None)
        scan_day(DAY, high_temperature=hot_window)
        log.refresh_from_db()
        self.assertEqual(log.priority, "p1")
        self.assertTrue(log.status_history.filter(note__endswith="priority set to P1").exists())

    # L4 -------------------------------------------------------------------------------------
    def test_repeat_is_recorded_for_a_vehicle_outside_the_top_n(self):
        InterventionDetectionRule.objects.create(top_n_per_alarm=1)
        cool = make_log(vehicle_number="MH01AA0002")
        def two_vehicles(day):
            hot = [dict(r, max_temperature=60.0) for r in hot_window(day, reg="MH01AA0001")]
            return hot + hot_window(day, reg="MH01AA0002")
        out = scan_day(DAY, high_temperature=two_vehicles)
        cool.refresh_from_db()
        self.assertIn("New occurrence on", cool.observation)
        self.assertEqual(BatteryInterventionLog.objects.filter(vehicle_number="MH01AA0001").count(), 1)
        self.assertIn("1 created, 1 added to an open ticket", out)

    def test_top_n_still_limits_new_tickets(self):
        InterventionDetectionRule.objects.create(top_n_per_alarm=1)
        def two_vehicles(day):
            return hot_window(day, reg="MH01AA0001") + hot_window(day, reg="MH01AA0002")
        out = scan_day(DAY, high_temperature=two_vehicles)
        self.assertEqual(BatteryInterventionLog.objects.count(), 1)
        self.assertIn("1 skipped (beyond top 1)", out)

    # L5 -------------------------------------------------------------------------------------
    def test_issue_summary_is_the_headline(self):
        scan_day(DAY, high_temperature=hot_window)
        log = BatteryInterventionLog.objects.get()
        self.assertGreater(len(log.issue.splitlines()), 1)
        self.assertEqual(log.issue_summary, log.issue.splitlines()[0])
        from reports.incidence_tracker import _tracker_row
        self.assertEqual(_tracker_row(log)[0][2], log.issue_summary)
