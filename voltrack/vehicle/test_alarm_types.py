from datetime import date

from django.test import SimpleTestCase, TestCase

from vehicle import alarm_types as at
from vehicle.forms import FirstNoticeForm
from vehicle.management.commands import generate_auto_battery_interventions as gen
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from vehicle.service.intervention_rules import alarm_filter_q


class MasterListTests(SimpleTestCase):
    def test_the_form_and_the_auto_scan_use_the_same_values(self):
        form_values = {v for v, _ in FirstNoticeForm.ALARM_TYPE_OPTIONS}
        self.assertEqual(form_values, set(at.ALARM_LABELS))
        for auto in (gen.ALARM_TEMPERATURE, gen.ALARM_JUMP_DROP, gen.ALARM_VOLTAGE_IMBALANCE, gen.ALARM_SOC_IMBALANCE):
            self.assertIn(auto, form_values)
        self.assertEqual(gen.ALARM_TEMPERATURE, "temperature_overheating")

    def test_display_names(self):
        self.assertEqual(at.alarm_label("temperature_overheating"), "Temperature/Overheating")
        self.assertEqual(at.alarm_label("soc_jump_drop"), "SOC Jumps/Drops")
        self.assertEqual(at.alarm_label("over_discharge"), "Over-discharge")
        self.assertEqual(at.alarm_label(""), "")
        self.assertEqual(at.alarm_label(None), "")

    def test_old_spellings_and_typed_names_resolve_to_the_stored_value(self):
        for raw in ("temperature", "Temperature", "Temperature/Overheating", " temperature overheating "):
            self.assertEqual(at.normalise_alarm(raw), "temperature_overheating", raw)
        for raw in ("Thermal Runaway", "thermal runaway", "thermal_runaway"):
            self.assertEqual(at.normalise_alarm(raw), "thermal_runaway", raw)
        self.assertEqual(at.alarm_label("temperature"), "Temperature/Overheating")

    def test_free_text_is_kept_and_shown_as_typed(self):
        self.assertEqual(at.normalise_alarm(" battery "), "battery")
        self.assertEqual(at.alarm_label("battery"), "battery")

    def test_filter_options_list_the_full_list_then_unknown_free_text(self):
        options = at.alarm_filter_options(["temperature", "battery", "Battery", "thermal_runaway", None])
        values = [v for v, _ in options]
        self.assertEqual(values[:len(at.ALARM_TYPE_CHOICES)], [v for v, _ in at.ALARM_TYPE_CHOICES])
        self.assertEqual(values[len(at.ALARM_TYPE_CHOICES):], ["battery"])   # 'temperature' folds into its stored value
        self.assertEqual(dict(options)["temperature_overheating"], "Temperature/Overheating")


class FilterTests(TestCase):
    def make(self, alarm, vehicle):
        return BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 12, 9), vehicle_number=vehicle, severity="high",
            depot="NAGPUR", alarm_type=alarm)

    def test_filtering_by_the_stored_value_finds_older_spellings_too(self):
        a = self.make("temperature_overheating", "MH01AA0001")
        b = self.make("temperature", "MH01AA0002")
        c = self.make("Temperature/Overheating", "MH01AA0003")
        self.make("bms_fault", "MH01AA0004")
        found = BatteryInterventionLog.objects.filter(alarm_filter_q("temperature_overheating"))
        self.assertEqual({l.pk for l in found}, {a.pk, b.pk, c.pk})
        # choosing an older spelling in a bookmarked link behaves the same
        self.assertEqual(BatteryInterventionLog.objects.filter(alarm_filter_q("temperature")).count(), 3)

    def test_free_text_filters_by_itself(self):
        self.make("battery", "MH01AA0005")
        self.make("bms_fault", "MH01AA0006")
        self.assertEqual(BatteryInterventionLog.objects.filter(alarm_filter_q("battery")).count(), 1)

    def test_the_form_stores_the_value_when_a_name_is_typed_under_other(self):
        form = FirstNoticeForm(data={"alarm_type": "other", "alarm_type_other": "Thermal Runaway"})
        form.is_valid()
        self.assertEqual(form.cleaned_data["alarm_type"], "thermal_runaway")
