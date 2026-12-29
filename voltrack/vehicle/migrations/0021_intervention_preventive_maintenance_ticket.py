from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("vehicle", "0020_merge_acknowledgement_and_priority"),
    ]

    operations = [
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="ticket_type",
            field=models.CharField(
                max_length=30, default="fault",
                choices=[("fault", "Fault"), ("preventive_maintenance", "Preventive Maintenance")]),
        ),
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="pm_category",
            field=models.CharField(
                max_length=10, blank=True, default="", choices=[("bcs", "BCS"), ("hv_lv", "HV / LV")],
                help_text="Category of a Preventive Maintenance ticket. Blank on fault tickets."),
        ),
    ]
