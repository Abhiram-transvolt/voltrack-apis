from django.db import migrations

CODE = "battery_intervention_pending_reminder"


def relabel(apps, schema_editor):
    """The unused pending-reminder email type now carries the morning overdue digest."""
    EmailUseCase = apps.get_model("email_service", "EmailUseCase")
    EmailUseCase.objects.filter(code=CODE).update(
        name="Battery Intervention - Overdue Digest",
        description="Morning list of interventions past their target closure date that are not yet resolved or closed.",
    )


def restore(apps, schema_editor):
    EmailUseCase = apps.get_model("email_service", "EmailUseCase")
    EmailUseCase.objects.filter(code=CODE).update(
        name="Battery Intervention - Pending Reminder",
        description="Reminder for interventions that are still pending.",
    )


class Migration(migrations.Migration):

    dependencies = [("email_service", "0003_general_email_rules")]

    operations = [migrations.RunPython(relabel, restore)]
