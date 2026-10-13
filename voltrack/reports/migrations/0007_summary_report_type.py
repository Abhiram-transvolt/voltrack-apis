from django.db import migrations, models


def csv_to_summary(apps, schema_editor):
    apps.get_model("reports", "ReportExportJob").objects.filter(report_type="summary_csv").update(
        report_type="summary"
    )


class Migration(migrations.Migration):
    """The Summary report is now a workbook, no longer a flat CSV."""

    dependencies = [("reports", "0006_report_export_job")]

    operations = [
        migrations.AlterField(
            model_name="reportexportjob",
            name="report_type",
            field=models.CharField(
                choices=[
                    ("incidence_tracker", "Incidence Resolution Tracker"),
                    ("full_detail", "Full detail report"),
                    ("summary", "Summary report"),
                ],
                default="incidence_tracker",
                max_length=30,
            ),
        ),
        migrations.RunPython(csv_to_summary, migrations.RunPython.noop),
    ]
