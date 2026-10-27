"""
Report download — background job tracking.

One row per background download: the Battery Intervention Report (Incidence
Resolution Tracker, full detail report, summary report) and the DTC Alerts day-wise report. The file is built by a
background task (see ``reports.tasks``), saved to default storage, and the user
gets a bell notification when it is ready — so they never have to wait on the
page. The row is the source of truth: a page refresh or a restart mid-build
never loses it.
"""

from datetime import timedelta

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

# A job still pending/running after this long lost its worker (killed, restarted, out of memory):
# nothing will ever finish it, so it must not block the user from asking again.
STALE_AFTER = timedelta(minutes=60)
STALE_ERROR = "This download did not finish. Please start it again."


class ReportExportJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="report_export_jobs"
    )

    class ReportType(models.TextChoices):
        INCIDENCE_TRACKER = "incidence_tracker", "Incidence Resolution Tracker"
        FULL_DETAIL = "full_detail", "Full detail report"
        SUMMARY = "summary", "Summary report"
        DTC_DAYWISE = "dtc_daywise", "DTC alerts day-wise detailed report"
        DTC_DAYWISE_SUMMARY = "dtc_daywise_summary", "DTC alerts day-wise summarised report"

    report_type = models.CharField(
        max_length=30, choices=ReportType.choices, default=ReportType.INCIDENCE_TRACKER
    )

    # The report page's GET filters (status, severity, date_from, ...) at click time.
    filters = models.JSONField(default=dict, blank=True)

    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    error = models.TextField(blank=True)
    row_count = models.PositiveIntegerField(default=0)

    # Finished .xlsx in Django default storage (S3 in prod, local disk in dev),
    # plus the name offered to the browser on download.
    file_path = models.CharField(max_length=500, blank=True)
    file_name = models.CharField(max_length=255, blank=True)

    celery_task_id = models.CharField(max_length=64, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "report_export_job"
        ordering = ["-created_at"]
        verbose_name = "Report export"
        verbose_name_plural = "Report exports"
        indexes = [models.Index(fields=["user", "-created_at"])]

    def __str__(self):
        return f"{self.user} · {self.report_type} · {self.status}"

    @classmethod
    def expire_stale(cls, user=None) -> int:
        """Mark jobs whose worker is gone as failed (one user's, or everyone's). Returns how many."""
        now = timezone.now()
        stale = cls.objects.filter(
            status__in=[cls.Status.PENDING, cls.Status.RUNNING], updated_at__lt=now - STALE_AFTER)
        if user is not None:
            stale = stale.filter(user=user)
        return stale.update(status=cls.Status.FAILED, error=STALE_ERROR, updated_at=now)

    @property
    def is_active(self) -> bool:
        return self.status in {self.Status.PENDING, self.Status.RUNNING}

    @property
    def ready(self) -> bool:
        return self.status == self.Status.SUCCEEDED and bool(self.file_path)
