"""
Celery tasks for the reports app.

``run_report_export`` builds one Battery Intervention Report download (see
``reports.report_exports.REPORT_TYPES``) for a
:class:`~reports.models.report_export_job.ReportExportJob`, saves it to default
storage and drops an in-app (bell) notification so the user can keep using the
app and download the file when it is ready.
"""

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

from celery import shared_task
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.urls import reverse
from django.utils import timezone

from dashboard.services.notificationservice import create_notification
from reports.models.report_export_job import ReportExportJob
from reports.report_exports import REPORT_TYPES

logger = logging.getLogger(__name__)

# Shown to the user for any failure; the real exception is logged server-side.
JOB_FRIENDLY_ERROR = "There might be some issue on our end — please try again after some time."


def _label(job: ReportExportJob) -> str:
    return REPORT_TYPES.get(job.report_type, {}).get("label", "Report")


def _spec(job: ReportExportJob) -> dict:
    return REPORT_TYPES.get(job.report_type, {})


def _download_link(job: ReportExportJob) -> str:
    return f"{reverse(_spec(job).get('download_url', 'reports:report_export_download'))}?job={job.id}"


def _notify(job: ReportExportJob) -> None:
    if job.notified_at:
        return
    label = _label(job)
    if job.status == ReportExportJob.Status.SUCCEEDED:
        spec = _spec(job)
        message = (
            spec["ready_text"].format(label=label, rows=job.row_count)
            if "ready_text" in spec else
            f"The {label.lower()} for {job.row_count} battery intervention log(s) is ready. "
            "Click here to download."
        )
        create_notification(job.user, f"Your {label} is ready", message, "success", _download_link(job))
    else:
        spec = _spec(job)
        message = (
            spec["failed_text"].format(label=label)
            if "failed_text" in spec else
            f"The {label.lower()} could not be generated. Open the Battery Intervention Report to try again."
        )
        create_notification(
            job.user, f"Your {label} failed", message, "error",
            reverse(spec.get("failed_url", "reports:battery_intervention_report")),
        )
    job.notified_at = timezone.now()
    job.save(update_fields=["notified_at", "updated_at"])


@shared_task(bind=True, name="reports.tasks.run_report_export", max_retries=0)
def run_report_export(self, job_id: int) -> dict:
    from reports.views.battery_intervention_report import _apply_filters
    from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

    try:
        job = ReportExportJob.objects.select_related("user").get(pk=job_id)
    except ReportExportJob.DoesNotExist:
        logger.warning("run_report_export: job %s not found", job_id)
        return {"job_id": job_id, "status": "missing"}

    job.celery_task_id = self.request.id or ""
    job.status = ReportExportJob.Status.RUNNING
    job.save(update_fields=["celery_task_id", "status", "updated_at"])

    try:
        spec = REPORT_TYPES[job.report_type]
        if "build_job" in spec:       # builds from its own source (e.g. the DTC events API), not intervention logs
            content, row_count = spec["build_job"](job)
        else:
            qs = _apply_filters(BatteryInterventionLog.objects.all(), SimpleNamespace(GET=job.filters))
            content = spec["build"](qs, job.filters)
            row_count = qs.count()

        stamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
        job.file_name = spec["file_name"](job) if "file_name" in spec else f"{spec['filename']}_{stamp}.{spec['ext']}"
        job.file_path = default_storage.save(
            f"report_exports/{job.user_id}/{job.id}.{spec['ext']}", ContentFile(content)
        )
        job.row_count = row_count
        job.status = ReportExportJob.Status.SUCCEEDED
        job.error = ""
        job.save(update_fields=["file_path", "file_name", "row_count", "status", "error", "updated_at"])
    except Exception:  # keep the task (and the notification) alive
        logger.exception("run_report_export %s (%s) crashed", job_id, job.report_type)
        job.status = ReportExportJob.Status.FAILED
        job.error = JOB_FRIENDLY_ERROR
        job.save(update_fields=["status", "error", "updated_at"])

    _notify(job)
    return {"job_id": job_id, "status": job.status, "row_count": job.row_count}


def _run_in_thread(job_id: int) -> None:
    from django.db import close_old_connections

    def _target():
        try:
            run_report_export.run(job_id)
        except Exception:
            logger.exception("threaded report export %s crashed", job_id)
        finally:
            close_old_connections()

    threading.Thread(target=_target, name=f"report-export-{job_id}", daemon=True).start()


def enqueue_report_export(job_id: int) -> str | None:
    """Queue on Celery when a broker is configured; otherwise (dev) run in a thread."""
    if getattr(settings, "CELERY_BROKER_URL", None):
        try:
            return run_report_export.delay(job_id).id
        except Exception:
            logger.warning(
                "report export %s: Celery broker unreachable, running in-thread",
                job_id, exc_info=True,
            )
    _run_in_thread(job_id)
    return None
