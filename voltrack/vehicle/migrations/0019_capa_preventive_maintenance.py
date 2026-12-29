from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("vehicle", "0018_intervention_external_team_work_logs"),
    ]

    operations = [
        migrations.AlterField(
            model_name="capaaction",
            name="action_type",
            field=models.CharField(
                max_length=30,
                choices=[
                    ("corrective", "Corrective"),
                    ("preventive", "Preventive"),
                    ("preventive_maintenance", "Preventive Maintenance"),
                ],
            ),
        ),
    ]
