from django.db import migrations

# Rows saved before the alarm list was unified (vehicle/alarm_types.py): old spellings and hand-typed
# display names become the stored value the form, the auto-scan and the filters now use.
RENAMES = {
    "temperature": "temperature_overheating",
    "thermal runaway": "thermal_runaway",
    "bms fault": "bms_fault",
    "cell imbalance": "cell_imbalance",
    "over-discharge": "over_discharge",
    "capacity degradation": "capacity_degradation",
    "physical damage": "physical_damage",
    "temperature/overheating": "temperature_overheating",
    "insulation failure": "insulation_failure",
    "voltage imbalance": "voltage_imbalance",
    "soc imbalance": "soc_imbalance",
}


def unify_alarm_types(apps, schema_editor):
    Log = apps.get_model("vehicle", "BatteryInterventionLog")
    for old, new in RENAMES.items():
        Log.objects.filter(alarm_type__iexact=old).exclude(alarm_type=new).update(alarm_type=new)


class Migration(migrations.Migration):

    dependencies = [
        ("vehicle", "0015_new_issue_id_format"),
    ]

    operations = [
        # Not reversible without losing which rows were which; the old spellings are equivalent anyway.
        migrations.RunPython(unify_alarm_types, migrations.RunPython.noop),
    ]
