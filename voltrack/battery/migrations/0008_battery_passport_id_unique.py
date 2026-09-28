from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("battery", "0007_backfill_battery_passport_id"),
    ]

    operations = [
        migrations.AlterField(
            model_name="batterymaster",
            name="battery_passport_id",
            field=models.CharField(
                blank=True,
                help_text="Unique identifier for the battery passport (Art. 77(3)) — auto-generated on save if left blank; this is the value encoded in the battery's QR label",
                max_length=255,
                unique=True,
                verbose_name="Battery Passport ID",
            ),
        ),
    ]
