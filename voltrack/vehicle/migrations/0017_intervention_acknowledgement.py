import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

STATUS_CHOICES = [
    ("open", "Open"),
    ("acknowledged", "Acknowledged"),
    ("in_progress", "In Progress"),
    ("under_review", "Under Review"),
    ("resolved", "Resolved"),
    ("closed", "Closed"),
]


def add_starting_history_row(apps, schema_editor):
    """Tickets that pre-date the status history have no timeline at all.

    Give each one a single starting row at its creation time (Open, by whoever reported it). Their
    later steps were never recorded, so none are invented: the timeline shows only what is known.
    """
    Log = apps.get_model("vehicle", "BatteryInterventionLog")
    Change = apps.get_model("vehicle", "InterventionStatusChange")
    with_history = set(Change.objects.values_list("log_id", flat=True).distinct())
    batch = []
    for log in Log.objects.exclude(pk__in=with_history).only("pk", "created_at", "reported_by_id").iterator():
        batch.append(Change(log_id=log.pk, from_status="", to_status="open",
                            changed_by_id=log.reported_by_id, changed_at=log.created_at))
        if len(batch) >= 1000:
            Change.objects.bulk_create(batch)
            batch = []
    if batch:
        Change.objects.bulk_create(batch)


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("vehicle", "0016_unify_alarm_type_values"),
    ]

    operations = [
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="acknowledged_by",
            field=models.ForeignKey(
                blank=True, editable=False, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="acknowledged_interventions",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="acknowledged_at",
            field=models.DateTimeField(
                blank=True, editable=False, null=True,
                help_text="The moment the ticket was acknowledged.",
            ),
        ),
        migrations.AddField(
            model_name="batteryinterventionlog",
            name="acknowledgement_note",
            field=models.CharField(
                blank=True, max_length=500,
                help_text="Optional note left when acknowledging (for example an expected visit time).",
            ),
        ),
        migrations.AlterField(
            model_name="batteryinterventionlog",
            name="status",
            field=models.CharField(choices=STATUS_CHOICES, default="open", max_length=20),
        ),
        migrations.RunPython(add_starting_history_row, migrations.RunPython.noop),
    ]
