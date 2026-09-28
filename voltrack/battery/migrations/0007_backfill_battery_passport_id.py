import uuid

from django.db import migrations


def backfill_passport_ids(apps, schema_editor):
    # Same generation scheme as BatteryMaster.save() — plain UUID4 strings —
    # so backfilled rows are indistinguishable from ones created after this
    # migration. Historical model has no save() override, so this is done
    # explicitly here rather than relying on it.
    BatteryMaster = apps.get_model("battery", "BatteryMaster")
    for battery in BatteryMaster.objects.filter(battery_passport_id__isnull=True):
        battery.battery_passport_id = str(uuid.uuid4())
        battery.save(update_fields=["battery_passport_id"])
    for battery in BatteryMaster.objects.filter(battery_passport_id=""):
        battery.battery_passport_id = str(uuid.uuid4())
        battery.save(update_fields=["battery_passport_id"])


def noop_reverse(apps, schema_editor):
    # Not reversible — generated IDs aren't derived from anything to undo to.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("battery", "0006_batterymaster_battery_category_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_passport_ids, noop_reverse),
    ]
