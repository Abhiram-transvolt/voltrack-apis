"""
Raw Data Dump — request + per-dataset job tracking.

One :class:`RawDataExport` per "Export" click. It fans out to one or two
:class:`RawDataExportJob` rows (``location`` and/or ``bms``), each mapping to a
job on the Voltrack export backend. A Celery task submits every job, polls it to
a terminal state (see ``dashboard.services.raw_data_service.run_export``), stores
the presigned download URLs, and notifies the user when the whole request is
ready.

The row is the source of truth the user's page reads from — a page refresh or a
backend restart mid-poll never loses the request.
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class RawDataExport(models.Model):
    """A single user request for a CSV data dump (fleet-wide or one vehicle)."""

    class Scope(models.TextChoices):
        FLEET = "fleet", "Fleet"
        VEHICLE = "vehicle", "Single vehicle"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"          # created, task not started/queued
        RUNNING = "running", "Running"          # >=1 job still polling
        SUCCEEDED = "succeeded", "Succeeded"    # every requested job SUCCEEDED
        PARTIAL = "partial", "Partly succeeded"  # some jobs ok, some failed
        FAILED = "failed", "Failed"             # every requested job failed
        EXPIRED = "expired", "Links expired"    # was ready, all URLs now stale

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="raw_data_exports"
    )

    scope = models.CharField(max_length=10, choices=Scope.choices, default=Scope.FLEET)
    registration_number = models.CharField(
        max_length=32, blank=True,
        help_text="Set when scope=vehicle; blank for a fleet-wide export.",
    )

    vendor = models.CharField(max_length=20)
    spv = models.CharField(max_length=20, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()

    # Which datasets were requested, e.g. ["location", "bms"].
    datasets = models.JSONField(default=list)

    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    celery_task_id = models.CharField(max_length=64, blank=True)
    error = models.TextField(blank=True)

    # Set once the "ready" notification has gone out, so a re-poll never
    # double-notifies.
    notified_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "raw_data_export"
        ordering = ["-created_at"]
        verbose_name = "Raw data export"
        verbose_name_plural = "Raw data exports"
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        who = self.registration_number if self.scope == self.Scope.VEHICLE else "fleet"
        return f"{self.user} · {self.vendor}/{who} · {self.start_date}..{self.end_date}"

    # ── state ────────────────────────────────────────────────────────────
    @property
    def is_terminal(self) -> bool:
        return self.status in {
            self.Status.SUCCEEDED, self.Status.PARTIAL,
            self.Status.FAILED, self.Status.EXPIRED,
        }

    @property
    def has_downloads(self) -> bool:
        return any(j.download_urls for j in self.jobs.all())

    def recompute_status(self, *, save: bool = True) -> str:
        """
        Roll the child job states up into the request status. Called by the task
        after each job finishes.
        """
        jobs = list(self.jobs.all())
        if not jobs:
            new = self.Status.PENDING
        else:
            states = {j.status for j in jobs}
            done_ok = {j for j in jobs if j.status == RawDataExportJob.Status.SUCCEEDED}
            done_bad = {
                j for j in jobs
                if j.status in RawDataExportJob.TERMINAL_BAD
            }
            if len(done_ok) + len(done_bad) < len(jobs):
                new = self.Status.RUNNING
            elif not done_bad:
                new = self.Status.SUCCEEDED
            elif not done_ok:
                new = self.Status.FAILED
            else:
                new = self.Status.PARTIAL
        self.status = new
        if save:
            self.save(update_fields=["status", "updated_at"])
        return new


class RawDataExportJob(models.Model):
    """One backend export job — the ``location`` or ``bms`` half of a request."""

    class Dataset(models.TextChoices):
        LOCATION = "location", "Location"
        BMS = "bms", "BMS"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"      # our row exists, not yet submitted
        QUEUED = "QUEUED", "Queued"         # backend states, mirrored verbatim
        RUNNING = "RUNNING", "Running"
        SUCCEEDED = "SUCCEEDED", "Succeeded"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"
        LOST = "LOST", "Lost (backend restart)"  # 404 mid-poll
        TIMEOUT = "TIMEOUT", "Timed out"         # exceeded poll cap

    TERMINAL_BAD = {Status.FAILED, Status.CANCELLED, Status.LOST, Status.TIMEOUT}

    export = models.ForeignKey(
        RawDataExport, on_delete=models.CASCADE, related_name="jobs"
    )
    dataset = models.CharField(max_length=10, choices=Dataset.choices)

    # Data source for THIS dataset. Usually the same as the request's vendor, but
    # a few SPVs use a different vendor for BMS vs location data (see
    # dashboard.vendor_spv_list), so it is resolved and stored per job.
    vendor = models.CharField(max_length=20, blank=True)

    # Columns actually sent (mandatory + user selection), for reproducibility.
    columns = models.JSONField(default=list)

    job_id = models.CharField(max_length=64, blank=True, db_index=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING
    )
    error = models.TextField(blank=True)
    data_scanned_mb = models.FloatField(null=True, blank=True)

    # [{file, size_bytes, size_mb, download_url}, ...] — normally one entry.
    download_urls = models.JSONField(default=list)
    # Presigned URLs live ~1h; after this, re-fetch status to re-issue them.
    urls_expire_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "raw_data_export_job"
        ordering = ["dataset"]
        constraints = [
            models.UniqueConstraint(
                fields=["export", "dataset"], name="uniq_export_dataset"
            ),
        ]

    def __str__(self):
        return f"{self.export_id}:{self.dataset} [{self.status}]"

    @property
    def is_terminal(self) -> bool:
        return self.status in self.TERMINAL_BAD or self.status == self.Status.SUCCEEDED

    @property
    def urls_expired(self) -> bool:
        return bool(self.urls_expire_at and timezone.now() >= self.urls_expire_at)

    def apply_success(self, status_payload: dict, *, save: bool = True) -> None:
        """Store the SUCCEEDED status payload from the backend."""
        self.status = self.Status.SUCCEEDED
        self.error = ""
        self.data_scanned_mb = status_payload.get("data_scanned_mb")
        self.download_urls = status_payload.get("download_urls") or []
        # `expires_in` is a human string ("1 hour"); treat as ~55 min to be safe.
        self.urls_expire_at = timezone.now() + timedelta(minutes=55)
        if save:
            self.save()

    def apply_failure(self, status: str, reason: str, *, save: bool = True) -> None:
        self.status = status
        self.error = (reason or "")[:2000]
        if save:
            self.save(update_fields=["status", "error", "updated_at"])
