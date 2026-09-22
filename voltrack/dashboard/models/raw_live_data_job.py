"""
24 Hrs Live Data — background job tracking.

Unlike :class:`RawDataExport` (which polls a *remote* backend job), this job
does the work itself: page TWINS' ``/fetch_points`` / ``/fetch_obd``, build the
.xlsx, save it, and notify. Modeled the same way so the page can reuse the
"start → leave the page → get notified → download" flow: a row here is the
source of truth a page refresh reads back, and the Celery/thread task updates
it exactly like ``run_raw_data_export`` does for exports.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.db import models


class RawLiveDataJob(models.Model):
    class Scope(models.TextChoices):
        FLEET = "fleet", "Fleet"
        VEHICLE = "vehicle", "Vehicle(s)"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        PARTIAL = "partial", "Partly complete"  # some datasets fetched, others failed
        FAILED = "failed", "Failed"

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="raw_live_data_jobs"
    )

    scope = models.CharField(max_length=10, choices=Scope.choices, default=Scope.FLEET)
    registration_number = models.CharField(max_length=255, blank=True)  # comma-separated
    spv = models.CharField(max_length=20)

    # TWINS timestamps ("2026-09-10T00:00:00Z") or blank for "last 24 h from now".
    start_time = models.CharField(max_length=32, blank=True)
    end_time = models.CharField(max_length=32, blank=True)

    # Which of "points" (geolocation) / "obd" (bms) were requested, and the
    # columns chosen for each (mandatory columns already folded in).
    datasets = models.JSONField(default=list)
    columns = models.JSONField(default=dict)

    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    error = models.TextField(blank=True)
    row_count = models.PositiveIntegerField(default=0)
    truncated = models.BooleanField(
        default=False, help_text="Hit the page cap before TWINS ran out of data."
    )

    # Where the finished .xlsx lives (Django default storage — S3 in prod,
    # local disk in dev), plus the name offered to the browser on download.
    file_path = models.CharField(max_length=500, blank=True)
    file_name = models.CharField(max_length=255, blank=True)

    celery_task_id = models.CharField(max_length=64, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "raw_live_data_job"
        ordering = ["-created_at"]
        verbose_name = "Raw live data job"
        verbose_name_plural = "Raw live data jobs"
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        who = self.registration_number or "fleet"
        return f"{self.user} · live/{self.spv}/{who} · {self.status}"

    @property
    def is_terminal(self) -> bool:
        return self.status in {self.Status.SUCCEEDED, self.Status.PARTIAL, self.Status.FAILED}

    @property
    def ready(self) -> bool:
        # PARTIAL still produced a real file -- just missing a dataset or two
        # (see dashboard.tasks.run_raw_live_export), so it's downloadable too.
        return self.status in {self.Status.SUCCEEDED, self.Status.PARTIAL} and bool(self.file_path)
