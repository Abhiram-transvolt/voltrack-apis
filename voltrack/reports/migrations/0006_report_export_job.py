from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """The tracker-only job table becomes the generic report-download job."""

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("reports", "0005_incidence_tracker_job"),
    ]

    operations = [
        migrations.RenameModel(old_name="IncidenceTrackerJob", new_name="ReportExportJob"),
        migrations.AlterModelTable(name="reportexportjob", table="report_export_job"),
        migrations.AlterModelOptions(
            name="reportexportjob",
            options={
                "ordering": ["-created_at"],
                "verbose_name": "Report export",
                "verbose_name_plural": "Report exports",
            },
        ),
        migrations.AlterField(
            model_name="reportexportjob",
            name="user",
            field=models.ForeignKey(
                on_delete=models.deletion.CASCADE,
                related_name="report_export_jobs",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.RenameIndex(
            model_name="reportexportjob",
            new_name="report_expo_user_id_5c3e35_idx",
            old_name="incidence_t_user_id_0a58b0_idx",
        ),
        migrations.AddField(
            model_name="reportexportjob",
            name="report_type",
            field=models.CharField(
                choices=[
                    ("incidence_tracker", "Incidence Resolution Tracker"),
                    ("full_detail", "Full detail report"),
                    ("summary_csv", "Summary report"),
                ],
                default="incidence_tracker",
                max_length=30,
            ),
        ),
    ]
