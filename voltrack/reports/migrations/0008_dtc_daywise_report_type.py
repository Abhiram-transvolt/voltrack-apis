from django.db import migrations, models


class Migration(migrations.Migration):
    """New report_type choices for the DTC Alerts day-wise downloads (detailed and summarised). Choices only live in Django: no database change."""

    dependencies = [("reports", "0007_summary_report_type")]

    operations = [
        migrations.AlterField(
            model_name="reportexportjob",
            name="report_type",
            field=models.CharField(
                choices=[
                    ("incidence_tracker", "Incidence Resolution Tracker"),
                    ("full_detail", "Full detail report"),
                    ("summary", "Summary report"),
                    ("dtc_daywise", "DTC alerts day-wise detailed report"),
                    ("dtc_daywise_summary", "DTC alerts day-wise summarised report"),
                ],
                default="incidence_tracker",
                max_length=30,
            ),
        ),
    ]
