import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

TEAM_CHOICES = [("field_team", "Field Team"), ("external_team", "External Team")]


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("vehicle", "0017_intervention_acknowledgement"),
    ]

    operations = [
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="resolver_type",
            field=models.CharField(
                blank=True, default="", max_length=20, choices=TEAM_CHOICES,
                help_text="Field Team or External Team. Blank on tickets resolved before this was recorded."),
        ),
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="external_team_involved",
            field=models.BooleanField(
                default=False,
                help_text="Turn on when an outside team (vendor, OEM, contractor) works on this ticket."),
        ),
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="external_team_name",
            field=models.CharField(
                blank=True, default="", max_length=150, help_text="Name of the external team or company."),
        ),
        migrations.AddField(
            model_name="resolvername",
            name="kind",
            field=models.CharField(
                default="field_team", max_length=20, choices=TEAM_CHOICES,
                help_text="Field Team (our own people) or External Team (vendor / OEM / contractor)"),
        ),
        migrations.CreateModel(
            name="InterventionWorkLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("team", models.CharField(max_length=20, choices=TEAM_CHOICES)),
                ("hours", models.DecimalField(
                    max_digits=6, decimal_places=2, help_text="Man-hours spent in this session.")),
                ("work_date", models.DateField(help_text="The day the work was done.")),
                ("person", models.CharField(
                    blank=True, default="", max_length=150, help_text="Who did the work (technician or vendor).")),
                ("note", models.CharField(blank=True, default="", max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("created_by", models.ForeignKey(
                    blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name="+", to=settings.AUTH_USER_MODEL)),
                ("log", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="work_logs",
                    to="vehicle.batteryinterventionlog")),
            ],
            options={"ordering": ["work_date", "id"]},
        ),
        migrations.AddIndex(
            model_name="interventionworklog",
            index=models.Index(fields=["log", "team"], name="vehicle_int_log_id_c0318a_idx"),
        ),
    ]
