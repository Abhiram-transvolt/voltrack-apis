from django.db import migrations

from email_service.constants import EMAIL_USE_CASES


def seed(apps, schema_editor):
    """Create the email use cases. Recipient lists are deliberately not seeded:
    they are entered on the Email Recipients admin page and live in the database."""
    EmailUseCase = apps.get_model("email_service", "EmailUseCase")
    for code, name, module, description, sort_order in EMAIL_USE_CASES:
        EmailUseCase.objects.get_or_create(
            code=code,
            defaults={
                "name": name,
                "module": module,
                "description": description,
                "sort_order": sort_order,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("email_service", "0001_email_recipient_rules"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
