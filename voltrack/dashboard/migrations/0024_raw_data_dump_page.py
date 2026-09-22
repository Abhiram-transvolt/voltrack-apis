"""
Seed the RBAC Page row for the Raw Data Dump page (code 5001).

New page — not a split of an existing one — so no group back-fill: it stays
invisible until an admin grants code 5001 to a group via Group Access, and
(per the current middleware) superusers also need the grant.
"""

from django.db import migrations

PAGE = {"code": "5001", "name": "Raw Data Dump", "section": "all", "project": ""}


def forwards(apps, schema_editor):
    Page = apps.get_model("dashboard", "Page")
    Page.objects.get_or_create(
        code=PAGE["code"],
        defaults={
            "name": PAGE["name"],
            "section": PAGE["section"],
            "project": PAGE["project"],
        },
    )


def backwards(apps, schema_editor):
    Page = apps.get_model("dashboard", "Page")
    Page.objects.filter(code=PAGE["code"]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0023_rawdataexport_rawdataexportjob_and_more"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
