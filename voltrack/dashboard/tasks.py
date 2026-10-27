"""
Celery tasks for the dashboard app.

``run_raw_data_export`` backs the Raw Data Dump page: it takes a
:class:`~dashboard.models.RawDataExport` row (already fanned out into one or two
:class:`~dashboard.models.RawDataExportJob` children by the view), submits every
job to the Voltrack export backend, polls each to a terminal state, stores the
presigned download URLs, and drops an in-app notification when the request is
ready — so the user can leave the page and come back.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from dashboard.models import RawDataExport, RawDataExportJob, RawLiveDataJob
from dashboard.services import raw_data_service as rds
from dashboard.services import raw_live_data_service as rls
from dashboard.services.notificationservice import create_notification

logger = logging.getLogger(__name__)

# Where the "ready" notification points. Wired to the real URL name in the
# Raw Data Dump view step; kept resolvable-with-fallback until then.
_FALLBACK_LINK = "/raw-data-dump/"

# Shown to the user for any backend/API failure (timeout, 5xx, connection
# drop, unexpected exception, ...). The real exception is always logged
# server-side first -- this is deliberately generic so a raw stack trace,
# internal URL, or backend error payload never reaches the UI.
JOB_FRIENDLY_ERROR = "There might be some issue on our end — please try again after some time."


def _detail_link(export: RawDataExport) -> str:
    try:
        from django.urls import reverse

        return f"{reverse('dashboard:raw_data_dump')}?export={export.id}"
    except Exception:
        return f"{_FALLBACK_LINK}?export={export.id}"


def _build_params(export: RawDataExport, job: RawDataExportJob) -> rds.ExportParams:
    return rds.ExportParams(
        vendor=job.vendor or export.vendor,
        start_date=export.start_date.strftime("%Y-%m-%d"),
        end_date=export.end_date.strftime("%Y-%m-%d"),
        spv=export.spv or None,
        registration_number=(
            export.registration_number
            if export.scope == RawDataExport.Scope.VEHICLE else None
        ),
        columns=list(job.columns or []),
    )


def _mirror_status(job: RawDataExportJob):
    """on_poll callback — copy the backend's QUEUED/RUNNING state onto our row."""

    def _cb(status_payload: dict):
        backend = (status_payload.get("status") or "").upper()
        if backend in {RawDataExportJob.Status.QUEUED, RawDataExportJob.Status.RUNNING}:
            if job.status != backend:
                job.status = backend
                job.save(update_fields=["status", "updated_at"])
        if not job.job_id and status_payload.get("job_id"):
            job.job_id = status_payload["job_id"]
            job.save(update_fields=["job_id", "updated_at"])

    return _cb


def _run_one_job(export: RawDataExport, job: RawDataExportJob) -> None:
    """Submit + poll a single dataset job; record the terminal outcome.

    Every failure branch logs the real exception server-side and stores only
    JOB_FRIENDLY_ERROR on the job -- the specifics (backend URL, HTTP status,
    raw API payload, Python traceback) are exactly what should never reach
    the UI, per JOB_FRIENDLY_ERROR's own docstring above.
    """
    params = _build_params(export, job)
    try:
        params.validate()
    except rds.RawDataValidationError as exc:
        # The one exception to the "always generic" rule: this is a bug in
        # our own param-building, not a backend/API failure, so it's worth
        # knowing about immediately rather than just in the logs.
        logger.error("raw-data export %s job %s: invalid params: %s", export.id, job.id, exc)
        job.apply_failure(RawDataExportJob.Status.FAILED, JOB_FRIENDLY_ERROR)
        return

    try:
        start = rds.start_export(job.dataset, params, validate=False)
        job.job_id = start.get("job_id", "")
        job.status = (start.get("status") or RawDataExportJob.Status.RUNNING).upper()
        job.save(update_fields=["job_id", "status", "updated_at"])

        status_payload = rds.run_export(
            job.dataset, params, job_id=job.job_id, on_poll=_mirror_status(job)
        )
        job.apply_success(status_payload)
        logger.info(
            "raw-data export %s job %s (%s) SUCCEEDED: %d file(s)",
            export.id, job.id, job.dataset, len(job.download_urls),
        )
    except rds.RawDataExportFailed as exc:
        logger.warning(
            "raw-data export %s job %s FAILED: status=%s reason=%s",
            export.id, job.id, exc.status, exc.reason or str(exc),
        )
        job.apply_failure(
            exc.status if exc.status in RawDataExportJob.Status.values
            else RawDataExportJob.Status.FAILED,
            JOB_FRIENDLY_ERROR,
        )
    except rds.RawDataJobNotFound as exc:
        logger.warning("raw-data export %s job %s LOST: %s", export.id, job.id, exc)
        job.apply_failure(RawDataExportJob.Status.LOST, JOB_FRIENDLY_ERROR)
    except rds.RawDataExportTimeout as exc:
        logger.warning("raw-data export %s job %s TIMED OUT: %s", export.id, job.id, exc)
        job.apply_failure(RawDataExportJob.Status.TIMEOUT, JOB_FRIENDLY_ERROR)
    except rds.RawDataAPIError as exc:
        logger.warning("raw-data export %s job %s API error: %s", export.id, job.id, exc)
        job.apply_failure(RawDataExportJob.Status.FAILED, JOB_FRIENDLY_ERROR)
    except Exception as exc:  # never let one job wedge the whole request
        logger.exception("raw-data export %s job %s crashed", export.id, job.id)
        job.apply_failure(RawDataExportJob.Status.FAILED, JOB_FRIENDLY_ERROR)


def _notify(export: RawDataExport) -> None:
    """Send the single 'ready'/'failed' notification for a finished request."""
    if export.notified_at:
        return

    span = f"{export.start_date:%d %b} to {export.end_date:%d %b %Y}"
    target = (
        export.registration_number
        if export.scope == RawDataExport.Scope.VEHICLE
        else f"{(export.spv or 'fleet').upper()} fleet"
    )
    link = _detail_link(export)

    if export.status == RawDataExport.Status.SUCCEEDED:
        create_notification(
            export.user,
            "Your data export is complete",
            f"The {target} export for {span} is ready. Click here to download.",
            "success", link,
        )
    elif export.status == RawDataExport.Status.PARTIAL:
        ok = ", ".join(
            j.dataset for j in export.jobs.all()
            if j.status == RawDataExportJob.Status.SUCCEEDED
        )
        create_notification(
            export.user,
            "Your data export is partly complete",
            f"The {target} export for {span} finished with only {ok} ready. "
            "Click here to download what completed.",
            "warning", link,
        )
    else:  # FAILED
        create_notification(
            export.user,
            "Your data export failed",
            f"The {target} export for {span} could not be completed. "
            "Open the page to try again.",
            "error", link,
        )

    export.notified_at = timezone.now()
    export.save(update_fields=["notified_at", "updated_at"])


@shared_task(bind=True, name="dashboard.tasks.run_raw_data_export", max_retries=0)
def run_raw_data_export(self, export_id: int) -> dict:
    """
    Drive one Raw Data Dump request to completion. Idempotent-ish: jobs already
    in a terminal state are skipped, so a re-run only resumes what's unfinished.
    """
    try:
        export = RawDataExport.objects.prefetch_related("jobs").get(pk=export_id)
    except RawDataExport.DoesNotExist:
        logger.warning("run_raw_data_export: export %s not found", export_id)
        return {"export_id": export_id, "status": "missing"}

    export.celery_task_id = self.request.id or ""
    export.status = RawDataExport.Status.RUNNING
    export.save(update_fields=["celery_task_id", "status", "updated_at"])

    for job in export.jobs.all():
        if job.is_terminal:
            continue
        _run_one_job(export, job)

    export.recompute_status()
    if export.is_terminal:
        _notify(export)

    logger.info("run_raw_data_export %s -> %s", export_id, export.status)
    return {
        "export_id": export_id,
        "status": export.status,
        "jobs": {j.dataset: j.status for j in export.jobs.all()},
    }


def _run_export_in_thread(export_id: int) -> None:
    """Run the export in a daemon thread (no Celery). For dev / no-broker setups."""
    from django.db import close_old_connections

    def _target():
        try:
            run_raw_data_export.run(export_id)  # .run() = execute the body now
        except Exception:
            logger.exception("threaded raw-data export %s crashed", export_id)
        finally:
            close_old_connections()

    threading.Thread(
        target=_target, name=f"raw-data-export-{export_id}", daemon=True
    ).start()


def enqueue_raw_data_export(export_id: int) -> str | None:
    """
    Hand a request to the background.

    Uses the Celery queue when a broker is configured (``CELERY_BROKER_URL``);
    otherwise, or if the broker is unreachable, falls back to a daemon thread so
    the feature works without extra infrastructure. Returns the Celery task id,
    or ``None`` for the threaded path.
    """
    if getattr(settings, "CELERY_BROKER_URL", None):
        try:
            return run_raw_data_export.delay(export_id).id
        except Exception:
            logger.warning(
                "raw-data export %s: Celery broker unreachable, running in-thread",
                export_id, exc_info=True,
            )
    _run_export_in_thread(export_id)
    return None


# ═══════════════════════════════════════════════════════════════════════════
# 24 Hrs Live Data — same "start → leave the page → notified → download" flow,
# but this job does the work itself (page TWINS, build the .xlsx) rather than
# polling a remote job.
# ═══════════════════════════════════════════════════════════════════════════
_LIVE_SHEET_NAME = {"points": "Geolocation", "obd": "BMS"}


def _live_detail_link(job: RawLiveDataJob) -> str:
    try:
        from django.urls import reverse

        return f"{reverse('dashboard:raw_data_dump')}?live_job={job.id}"
    except Exception:
        return f"{_FALLBACK_LINK}?live_job={job.id}"


def _notify_live(job: RawLiveDataJob) -> None:
    if job.notified_at:
        return

    target = job.registration_number or f"{(job.spv or 'fleet').upper()} fleet"
    link = _live_detail_link(job)

    if job.status == RawLiveDataJob.Status.SUCCEEDED:
        create_notification(
            job.user,
            "Your live data Excel is ready",
            f"The 24h live export for {target} is ready. Click here to download.",
            "success", link,
        )
    elif job.status == RawLiveDataJob.Status.PARTIAL:
        create_notification(
            job.user,
            "Your live data Excel is partly ready",
            f"The 24h live export for {target} finished with only part of the "
            "data. Click here to download what's ready.",
            "warning", link,
        )
    else:
        create_notification(
            job.user,
            "Your live data export failed",
            f"The 24h live export for {target} could not be completed. "
            "Open the page to try again.",
            "error", link,
        )

    job.notified_at = timezone.now()
    job.save(update_fields=["notified_at", "updated_at"])


@shared_task(bind=True, name="dashboard.tasks.run_raw_live_export", max_retries=0)
def run_raw_live_export(self, job_id: int) -> dict:
    """
    Page every requested TWINS dataset for one :class:`RawLiveDataJob`, build the
    .xlsx, save it via Django's default storage, and notify the user.
    """
    try:
        job = RawLiveDataJob.objects.get(pk=job_id)
    except RawLiveDataJob.DoesNotExist:
        logger.warning("run_raw_live_export: job %s not found", job_id)
        return {"job_id": job_id, "status": "missing"}

    job.celery_task_id = self.request.id or ""
    job.status = RawLiveDataJob.Status.RUNNING
    job.save(update_fields=["celery_task_id", "status", "updated_at"])

    try:
        specs = []
        total_rows = 0
        truncated = False
        # Each dataset is fetched independently: a transient TWINS failure on
        # just one (e.g. BMS times out) used to discard the OTHER dataset's
        # already-successful data and fail the whole job. Now it only drops
        # the one that actually failed -- the file still gets built from
        # whatever succeeded, and the job is marked PARTIAL rather than
        # FAILED so the user gets a usable file instead of nothing.
        failed_datasets: list[str] = []
        # A dataset can come back with a clean 200 OK and zero rows -- TWINS
        # simply has nothing for that vehicle/time window (e.g. a BMS unit
        # that hasn't reported in). That's not an error (nothing to retry or
        # log as a failure), but it used to be silently indistinguishable
        # from a real result: the job showed "Succeeded" with an empty sheet
        # and no indication anything was missing. Track it separately so the
        # user gets the same PARTIAL notice they'd get for a real failure.
        empty_datasets: list[str] = []

        def _fetch_one(dataset: str):
            vendor = rls.vendor_for(dataset, job.spv)
            if not vendor:
                raise rls.RawLiveDataError(f"no vendor configured for {job.spv}")
            return rls.fetch_live_points(
                dataset, vendor=vendor, spv=job.spv,
                registration_number=job.registration_number or None,
                start_time=job.start_time or None,
                end_time=job.end_time or None,
            )

        # Geolocation and BMS are independent TWINS endpoints -- paging one
        # doesn't need to finish before the other starts. Fetching them
        # concurrently (rather than one after another) roughly halves wall
        # time for a two-dataset request and, since each call is a fresh
        # `requests.get` with its own params, running them in parallel
        # threads is safe (no shared mutable state between them).
        job_started = time.perf_counter()
        results: dict[str, tuple[list[dict], dict]] = {}
        errors: dict[str, rls.RawLiveDataError] = {}
        with ThreadPoolExecutor(max_workers=len(job.datasets) or 1) as pool:
            future_to_dataset = {
                pool.submit(_fetch_one, dataset): dataset for dataset in job.datasets
            }
            for future in as_completed(future_to_dataset):
                dataset = future_to_dataset[future]
                try:
                    results[dataset] = future.result()
                except rls.RawLiveDataError as exc:
                    errors[dataset] = exc

        for dataset in job.datasets:
            columns = job.columns.get(dataset) or []
            sheet_name = _LIVE_SHEET_NAME.get(dataset, dataset)
            if dataset in errors:
                logger.warning(
                    "run_raw_live_export %s: %s dataset failed, continuing with the rest: %s",
                    job_id, sheet_name, errors[dataset],
                )
                failed_datasets.append(sheet_name)
                continue
            rows, meta = results[dataset]
            total_rows += len(rows)
            truncated = truncated or bool(meta.get("truncated"))
            # Add a derived GPS Time (IST) column next to the raw (UTC)
            # gps_time -- readers shouldn't have to do the +5:30 conversion
            # by hand.
            columns = rls.with_gps_time_ist(rows, columns)
            specs.append((sheet_name, rows, columns))
            if not rows:
                logger.warning(
                    "run_raw_live_export %s: %s dataset returned zero rows for vehicle=%r window=%r-%r",
                    job_id, sheet_name, job.registration_number, job.start_time, job.end_time,
                )
                empty_datasets.append(sheet_name)

        if not specs:
            # Every requested dataset failed -- nothing to build a file from,
            # so this is a full failure (caught below like before).
            raise rls.RawLiveDataError(
                "all requested datasets failed: " + ", ".join(failed_datasets)
            )

        fetched_at = time.perf_counter()
        xlsx = rls.build_multi_sheet_workbook(specs)
        built_at = time.perf_counter()

        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        from django.utils.text import slugify

        stamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
        who = slugify(job.registration_number) if job.registration_number else "fleet"
        job.file_name = f"live24h_{slugify(job.spv)}_{who}_{stamp}.xlsx"
        job.file_path = default_storage.save(
            f"raw_live_exports/{job.user_id}/{job.id}.xlsx", ContentFile(xlsx)
        )
        job.row_count = total_rows
        job.truncated = truncated
        if failed_datasets or empty_datasets:
            job.status = RawLiveDataJob.Status.PARTIAL
            notes = []
            if failed_datasets:
                included = ", ".join(name for name, _, _ in specs)
                notes.append(
                    f"{', '.join(failed_datasets)} could not be loaded — the file "
                    f"only includes {included}."
                )
            if empty_datasets:
                notes.append(
                    f"{', '.join(empty_datasets)} returned no data for the selected "
                    "vehicle(s)/time window."
                )
            job.error = " ".join(notes)
        else:
            job.status = RawLiveDataJob.Status.SUCCEEDED
            job.error = ""
        job.save(update_fields=[
            "file_path", "file_name", "row_count", "truncated", "status", "error", "updated_at",
        ])
        logger.info(
            "run_raw_live_export %s %s: %d rows, %d/%d dataset(s) OK, truncated=%s "
            "[fetch %.1fs (%s), build %.1fs, save %.1fs, total %.1fs, file %.1f MB]",
            job_id, job.status, total_rows, len(specs), len(specs) + len(failed_datasets), truncated,
            fetched_at - job_started,
            ", ".join(f"{d} {m.get('fetch_seconds')}s/{m.get('pages')}p" for d, (_, m) in results.items()),
            built_at - fetched_at, time.perf_counter() - built_at, time.perf_counter() - job_started,
            len(xlsx) / 1e6,
        )
    except rls.RawLiveDataError as exc:
        logger.warning("run_raw_live_export %s failed: %s", job_id, exc)
        job.status = RawLiveDataJob.Status.FAILED
        job.error = JOB_FRIENDLY_ERROR
        job.save(update_fields=["status", "error", "updated_at"])
    except Exception as exc:  # keep the task (and the notification) alive
        logger.exception("run_raw_live_export %s crashed", job_id)
        job.status = RawLiveDataJob.Status.FAILED
        job.error = JOB_FRIENDLY_ERROR
        job.save(update_fields=["status", "error", "updated_at"])

    _notify_live(job)
    return {"job_id": job_id, "status": job.status, "row_count": job.row_count}


def _run_live_export_in_thread(job_id: int) -> None:
    from django.db import close_old_connections

    def _target():
        try:
            run_raw_live_export.run(job_id)
        except Exception:
            logger.exception("threaded raw-live export %s crashed", job_id)
        finally:
            close_old_connections()

    threading.Thread(
        target=_target, name=f"raw-live-export-{job_id}", daemon=True
    ).start()


def enqueue_raw_live_export(job_id: int) -> str | None:
    """Same broker-or-thread fallback as :func:`enqueue_raw_data_export`."""
    if getattr(settings, "CELERY_BROKER_URL", None):
        try:
            return run_raw_live_export.delay(job_id).id
        except Exception:
            logger.warning(
                "raw-live export %s: Celery broker unreachable, running in-thread",
                job_id, exc_info=True,
            )
    _run_live_export_in_thread(job_id)
    return None
