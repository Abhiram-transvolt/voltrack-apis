"""
Seed the RBAC Page row for the DTC Resolution Guide (code 311).

New page, so no group back-fill: it stays invisible until an admin grants code 311 to a group via
Group Access (superusers need the grant too, as for every page).
"""

from django.db import migrations

PAGE = {"code": "311", "name": "DTC Resolution Guide", "section": "all", "project": ""}


def forwards(apps, schema_editor):
    Page = apps.get_model("dashboard", "Page")
    Page.objects.get_or_create(
        code=PAGE["code"],
        defaults={"name": PAGE["name"], "section": PAGE["section"], "project": PAGE["project"]},
    )


def backwards(apps, schema_editor):
    Page = apps.get_model("dashboard", "Page")
    Page.objects.filter(code=PAGE["code"]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0028_alter_rawlivedatajob_status"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
