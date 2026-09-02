"""
Split the "Dashboard" (101) sidebar bundle into three independently grantable
pages: Dashboard (101), Tear Sheet (102), Live Fleet Alerts (103).

Previously the sidebar showed all three links behind a single
``'101' in user_page_codes or '1210' in user_page_codes`` check, so granting
only "Dashboard" still revealed Tear Sheet and Live Fleet Alerts. This adds the
two missing Page rows and back-fills 101/102/103 to every group that currently
holds ``101`` *or* the legacy fallback code ``1210`` (the old template honored
both), so existing users keep what they see today while new/narrow grants
(e.g. dashboard-only) behave correctly.
"""

from django.db import migrations

NEW_PAGES = [
    {"code": "102", "name": "Tear Sheet", "section": "all", "project": ""},
    {"code": "103", "name": "Live Fleet Alerts", "section": "all", "project": ""},
]

# Groups holding any of these codes were shown the Dashboard + Tear Sheet +
# Live Fleet Alerts links by the pre-split sidebar.
LEGACY_BUNDLE_CODES = {"101", "1210"}


def forwards(apps, schema_editor):
    Page = apps.get_model("dashboard", "Page")
    GroupAccess = apps.get_model("dashboard", "GroupAccess")

    for spec in NEW_PAGES:
        Page.objects.get_or_create(
            code=spec["code"],
            defaults={
                "name": spec["name"],
                "section": spec["section"],
                "project": spec["project"],
            },
        )

    # Resolve the three target pages. 101 should already exist; guard anyway so
    # the migration is safe on a DB that never had it.
    pages_by_code = {
        p.code: p for p in Page.objects.filter(code__in=["101", "102", "103"])
    }

    for ga in GroupAccess.objects.prefetch_related("pages"):
        codes = set(ga.pages.values_list("code", flat=True))
        if not (codes & LEGACY_BUNDLE_CODES):
            continue
        for code in ("101", "102", "103"):
            if code not in codes and code in pages_by_code:
                ga.pages.add(pages_by_code[code])


def backwards(apps, schema_editor):
    Page = apps.get_model("dashboard", "Page")
    GroupAccess = apps.get_model("dashboard", "GroupAccess")

    pages = list(Page.objects.filter(code__in=["102", "103"]))
    for ga in GroupAccess.objects.all():
        ga.pages.remove(*pages)
    Page.objects.filter(code__in=["102", "103"]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0021_api_usage_log_partitioned_table"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
