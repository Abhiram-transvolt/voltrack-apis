"""
Raw Data Dump service — client for the async CSV-export APIs on "Voltrack APIs".

Two endpoint pairs, one per source table:

    location  -> unified.location  (GPS / telemetry per vehicle)
    bms       -> unified.bms       (battery-management-system data per vehicle)

Each pair is:
    POST /api/v1/raw-data/<dataset>/export                 -> starts a job, returns job_id (non-blocking)
    GET  /api/v1/raw-data/<dataset>/export/status/{job_id} -> QUEUED|RUNNING -> SUCCEEDED|FAILED|CANCELLED

Auth: header ``x-api-key`` on every POST/GET here. The presigned S3 ``download_url``
returned on success is the one exception — it is pre-authorised, fetch it with a
plain GET and NO ``x-api-key`` header (see :func:`download_csv`).

This module is the transport + orchestration layer only:

    start_location_export / get_location_export_status
    start_bms_export      / get_bms_export_status
    run_export(...)   -> submit, poll to a terminal state, return the status dict
    download_csv(...) -> stream a presigned URL to disk / a file object

Column selection and the Django job/notification wiring live in the view + a
Celery task built on top of this (next steps).

Config (voltrack/settings.py, from env):
    VOLTRACK_API_BASE_URL   ".../api/v1" — paths here hang off it as /raw-data/...
    VOLTRACK_API_TOKEN       sent as the ``x-api-key`` header on every POST/GET
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import IO, Iterable

import requests
from django.conf import settings
from dashboard.spv_registry import derived, SPV_REGISTRY, projects_with

logger = logging.getLogger(__name__)

# ── Contract constants ──────────────────────────────────────────────────────
DATASETS = ("location", "bms")

SPVS = derived(lambda: set(spv.lower() for spv in projects_with("raw_data_dump")))
# "iplt" is a second Ultratech feed that no project lists as its main vendor.
VENDORS = derived(lambda: set({"iplt"} | {SPV_REGISTRY[spv].vendor for spv in projects_with("raw_data_dump")}
                    | {SPV_REGISTRY[spv].soh_vendor for spv in projects_with("raw_data_dump")}))

# Job lifecycle. Anything not terminal = still running (keep polling).
RUNNING_STATES = frozenset({"QUEUED", "RUNNING"})
TERMINAL_OK = "SUCCEEDED"
TERMINAL_BAD = frozenset({"FAILED", "CANCELLED"})

# Client-side cap, tighter than the backend's own <= 7 day limit (kept
# conservative here; the backend would still accept up to 7 if this changes).
# Counted as calendar days inclusive of both start and end date (2 = e.g. the 10th and 11th).
MAX_SPAN_DAYS = 2
MAX_LOOKBACK_DAYS = 90  # start_date must be >= today - 90 days (last 3 months)
DATE_FMT = "%Y-%m-%d"

# Polling defaults (expected completion: seconds to a few minutes).
POLL_INITIAL_SECONDS = 5
POLL_MAX_SECONDS = 30
POLL_BACKOFF = 1.5
POLL_TOTAL_TIMEOUT_SECONDS = 15 * 60
# A status poll that hits a gateway blip (502/503/504/429) or a transport
# error says nothing about the job itself, so retry before giving up. 500 is
# included on purpose: the backend's job store is in memory, and a restart or
# overload surfaces as a transient 500 on the status endpoint.
POLL_MAX_TRANSIENT_ERRORS = 6
_TRANSIENT_HTTP = {429, 500, 502, 503, 504}

# How long a just-started job is allowed to 404 on the status endpoint before
# that's treated as a real "lost job" instead of eventual-consistency lag.
STARTUP_GRACE_SECONDS = 60

# Network timeouts for the control-plane calls (NOT the S3 download).
_HTTP_TIMEOUT = (10, 30)  # (connect, read)
_DOWNLOAD_CHUNK = 1 << 20  # 1 MiB


# ── Errors ─────────────────────────────────────────────────────────────────
class RawDataError(Exception):
    """Base for every error raised by this module."""


class RawDataValidationError(RawDataError):
    """Client-side validation failed — the request was never sent."""


class RawDataAPIError(RawDataError):
    """Backend returned a 4xx/5xx. ``detail`` is the FastAPI ``detail`` payload."""

    def __init__(self, message: str, *, status_code: int | None = None, detail=None):
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class RawDataJobNotFound(RawDataAPIError):
    """
    Status endpoint returned 404. Jobs are tracked in memory on the backend, so a
    404 for a job_id that was valid before means the backend restarted and the
    job is lost — the caller should re-submit.
    """


class RawDataExportFailed(RawDataError):
    """Job reached FAILED / CANCELLED. ``reason`` is the backend ``error`` string."""

    def __init__(self, message: str, *, status: str, reason: str | None = None, job_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.job_id = job_id


class RawDataExportTimeout(RawDataError):
    """Polling hit the total-wait cap before the job reached a terminal state."""

    def __init__(self, message: str, *, job_id: str, last_status: str | None = None):
        super().__init__(message)
        self.job_id = job_id
        self.last_status = last_status


# ── Request params ─────────────────────────────────────────────────────────
@dataclass(slots=True)
class ExportParams:
    """
    Query-string params shared by both endpoint pairs. ``columns`` is optional —
    omit for "all columns of the table"; pass an explicit list for a stable CSV
    schema across runs (recommended).
    """

    vendor: str
    start_date: str          # YYYY-MM-DD
    end_date: str            # YYYY-MM-DD
    spv: str | None = None
    registration_number: str | None = None   # omit -> fleet-wide export
    columns: list[str] = field(default_factory=list)

    def validate(self, *, today: date | None = None) -> None:
        """Raise :class:`RawDataValidationError` on any contract violation."""
        today = today or _ist_today()
        errors: list[str] = []

        if not self.vendor or self.vendor.lower() not in VENDORS:
            errors.append(
                f"vendor must be one of {sorted(VENDORS)} (got {self.vendor!r})"
            )
        if self.spv is not None and self.spv.lower() not in SPVS:
            errors.append(f"spv must be one of {sorted(SPVS)} (got {self.spv!r})")

        start = _parse_date(self.start_date, "start_date", errors)
        end = _parse_date(self.end_date, "end_date", errors)
        if start and end:
            if end < start:
                errors.append("end_date must be >= start_date")
            if end >= today:
                errors.append("end_date must be yesterday or earlier (data is available up to yesterday)")
            # MAX_SPAN_DAYS counts calendar days inclusive: 2 = e.g. the 10th and the 11th.
            days_selected = (end - start).days + 1
            if days_selected > MAX_SPAN_DAYS:
                errors.append(
                    f"date span must be <= {MAX_SPAN_DAYS} days "
                    f"(got {days_selected} days)"
                )
            if (today - start).days > MAX_LOOKBACK_DAYS:
                errors.append(
                    f"start_date must be within the last {MAX_LOOKBACK_DAYS} days"
                )

        if not isinstance(self.columns, (list, tuple)):
            errors.append("columns must be a list of column names")
        elif any(not isinstance(c, str) or not c.strip() for c in self.columns):
            errors.append("columns must be non-empty strings")

        if errors:
            raise RawDataValidationError("; ".join(errors))

    def to_query(self) -> list[tuple[str, str]]:
        """
        Flat (key, value) pairs for the query string. ``columns`` is sent as
        repeated ``columns=<name>`` params (the backend also accepts a single
        comma-joined value; repeated is unambiguous).
        """
        q: list[tuple[str, str]] = [
            ("vendor", self.vendor.lower()),
            ("start_date", self.start_date),
            ("end_date", self.end_date),
        ]
        if self.spv:
            q.append(("spv", self.spv.lower()))
        if self.registration_number:
            q.append(("registration_number", self.registration_number.strip()))
        # De-dupe while preserving order.
        for col in dict.fromkeys(c.strip() for c in self.columns if c and c.strip()):
            q.append(("columns", col))
        return q


def _parse_date(value: str, label: str, errors: list[str]) -> date | None:
    try:
        return datetime.strptime(str(value), DATE_FMT).date()
    except (TypeError, ValueError):
        errors.append(f"{label} must be YYYY-MM-DD (got {value!r})")
        return None


def _ist_today() -> date:
    """Today's calendar date in IST — dates in this API are IST calendar days."""
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


# ── Config / HTTP ──────────────────────────────────────────────────────────
def _base_url() -> str:
    base = getattr(settings, "VOLTRACK_API_BASE_URL", None)
    if not base:
        raise RawDataError("VOLTRACK_API_BASE_URL is not configured")
    return base.rstrip("/")


def _api_key() -> str:
    key = getattr(settings, "VOLTRACK_API_TOKEN", None)
    if not key:
        raise RawDataError("VOLTRACK_API_TOKEN is not configured")
    return key


def _endpoint(dataset: str, *suffix: str) -> str:
    if dataset not in DATASETS:
        raise RawDataValidationError(
            f"dataset must be one of {DATASETS} (got {dataset!r})"
        )
    return "/".join([_base_url(), "raw-data", dataset, "export", *suffix])


def _request(method: str, url: str, **kwargs) -> dict:
    """
    Call a control-plane endpoint (POST start / GET status). Always sends the
    ``x-api-key`` header. Translates transport + HTTP errors into RawData*.
    """
    headers = {"x-api-key": _api_key(), "Accept": "application/json"}
    headers.update(kwargs.pop("headers", {}) or {})
    try:
        resp = requests.request(
            method, url, headers=headers, timeout=_HTTP_TIMEOUT, **kwargs
        )
    except requests.exceptions.RequestException as exc:
        raise RawDataAPIError(f"request to {url} failed: {exc}") from exc

    detail = None
    if resp.content:
        try:
            detail = resp.json()
        except ValueError:
            detail = resp.text[:500] or None
    if isinstance(detail, dict) and "detail" in detail:
        detail = detail["detail"]

    if resp.status_code == 404:
        raise RawDataJobNotFound(
            "job not found (backend restarted or job expired) — re-submit",
            status_code=404,
            detail=detail,
        )
    if not resp.ok:
        raise RawDataAPIError(
            f"{method} {url} -> HTTP {resp.status_code}: {detail}",
            status_code=resp.status_code,
            detail=detail,
        )

    if isinstance(detail, dict):
        return detail
    return {"raw": detail}


# ── Client: start / status ─────────────────────────────────────────────────
def start_export(dataset: str, params: ExportParams, *, validate: bool = True) -> dict:
    """
    POST /api/v1/raw-data/<dataset>/export — starts a job, returns immediately.

    Returns the start payload: ``{"job_id", "status", "format", "message"}``.
    """
    if validate:
        params.validate()
    url = _endpoint(dataset)
    payload = _request("POST", url, params=params.to_query())
    job_id = payload.get("job_id")
    logger.info(
        "raw-data %s export started job_id=%s status=%s vendor=%s spv=%s "
        "range=%s..%s reg=%s cols=%d",
        dataset, job_id, payload.get("status"), params.vendor, params.spv,
        params.start_date, params.end_date, params.registration_number or "-",
        len(params.columns),
    )
    if not job_id:
        raise RawDataAPIError(
            f"start_export({dataset}) response missing job_id: {payload}"
        )
    return payload


def get_export_status(dataset: str, job_id: str) -> dict:
    """
    GET /api/v1/raw-data/<dataset>/export/status/{job_id}.

    Returns the status payload as-is. On success it carries ``download_urls``
    (list of ``{file, size_bytes, size_mb, download_url}``) and ``expires_in``.
    Raises :class:`RawDataJobNotFound` on 404.
    """
    if not job_id:
        raise RawDataValidationError("job_id is required")
    url = _endpoint(dataset, "status", str(job_id))
    return _request("GET", url)


# Named wrappers required by the contract.
def start_location_export(params: ExportParams, **kw) -> dict:
    return start_export("location", params, **kw)


def get_location_export_status(job_id: str) -> dict:
    return get_export_status("location", job_id)


def start_bms_export(params: ExportParams, **kw) -> dict:
    return start_export("bms", params, **kw)


def get_bms_export_status(job_id: str) -> dict:
    return get_export_status("bms", job_id)


# ── Orchestration: submit + poll to terminal ───────────────────────────────
def run_export(
    dataset: str,
    params: ExportParams,
    *,
    job_id: str | None = None,
    poll_initial: float = POLL_INITIAL_SECONDS,
    poll_max: float = POLL_MAX_SECONDS,
    backoff: float = POLL_BACKOFF,
    total_timeout: float = POLL_TOTAL_TIMEOUT_SECONDS,
    on_poll=None,
    sleep=time.sleep,
) -> dict:
    """
    Submit an export (or resume ``job_id``), poll the status endpoint with
    capped exponential backoff until it reaches a terminal state, and return the
    successful status dict (the one with ``download_urls``).

    Raises:
        RawDataValidationError  bad params (never sent)
        RawDataExportFailed     job ended FAILED / CANCELLED
        RawDataExportTimeout    still running at ``total_timeout``
        RawDataJobNotFound      job lost mid-poll (backend restart), or still
                                 not visible to the status endpoint after the
                                 startup grace period — re-submit
        RawDataAPIError         other backend / transport error

    ``on_poll(status_dict)`` is called after every status read — use it to
    surface progress. Blocking; run it in a worker (Celery task), not a request.

    A freshly started job can 404 on the status endpoint for a moment if the
    backend's job store is only eventually consistent with its job-creation
    path — including when the caller already called ``start_export`` itself
    and passes the resulting ``job_id`` straight in, which is how the Celery
    task uses this function. To avoid surfacing that as a spurious "job not
    found" failure, a 404 within ``STARTUP_GRACE_SECONDS`` of this call is
    treated as "not visible yet" and retried like a normal in-progress poll;
    only a 404 after the grace period is treated as fatal (a genuinely lost
    job keeps 404ing and still raises once the grace period elapses).
    """
    if job_id is None:
        job_id = start_export(dataset, params)["job_id"]

    deadline = time.monotonic() + total_timeout
    started_at = time.monotonic()
    wait = poll_initial
    last_status: str | None = None
    transient_errors = 0

    while True:
        try:
            status = get_export_status(dataset, job_id)
            transient_errors = 0
        except RawDataJobNotFound:
            if time.monotonic() - started_at > STARTUP_GRACE_SECONDS:
                raise
            logger.info(
                "raw-data %s export job_id=%s not visible yet (startup grace "
                "period), retrying in %.1fs", dataset, job_id, wait,
            )
            if time.monotonic() + wait > deadline:
                # Reachable only with a caller-supplied total_timeout shorter
                # than STARTUP_GRACE_SECONDS (the default 15 min timeout never
                # gets here — the grace-period check above raises first). The
                # job genuinely never became visible within the time budget,
                # which is a timeout, not "not found".
                raise RawDataExportTimeout(
                    f"raw-data {dataset} export job_id={job_id} never became "
                    f"visible to the status endpoint within {total_timeout:.0f}s",
                    job_id=job_id, last_status=None,
                )
            sleep(wait)
            wait = min(wait * backoff, poll_max)
            continue
        except RawDataAPIError as exc:
            transient = exc.status_code is None or exc.status_code in _TRANSIENT_HTTP
            transient_errors += 1
            if not transient or transient_errors > POLL_MAX_TRANSIENT_ERRORS:
                raise
            if time.monotonic() + wait > deadline:
                raise
            logger.warning(
                "raw-data %s export job_id=%s status poll failed (%d/%d), retrying in %.1fs: %s",
                dataset, job_id, transient_errors, POLL_MAX_TRANSIENT_ERRORS, wait, exc,
            )
            sleep(wait)
            wait = min(wait * backoff, poll_max)
            continue
        last_status = status.get("status")
        if on_poll is not None:
            try:
                on_poll(status)
            except Exception:  # progress callback must never break polling
                logger.exception("raw-data run_export on_poll callback failed")

        if last_status == TERMINAL_OK:
            logger.info(
                "raw-data %s export job_id=%s SUCCEEDED (%s file(s), %s MB scanned)",
                dataset, job_id, len(status.get("download_urls") or []),
                status.get("data_scanned_mb"),
            )
            return status
        if last_status in TERMINAL_BAD:
            reason = status.get("error") or status.get("message")
            raise RawDataExportFailed(
                f"raw-data {dataset} export {last_status}: {reason}",
                status=last_status, reason=reason, job_id=job_id,
            )

        if time.monotonic() + wait > deadline:
            raise RawDataExportTimeout(
                f"raw-data {dataset} export job_id={job_id} still {last_status} "
                f"after {total_timeout:.0f}s",
                job_id=job_id, last_status=last_status,
            )
        sleep(wait)
        wait = min(wait * backoff, poll_max)


def refresh_download_urls(dataset: str, job_id: str) -> list[dict]:
    """
    Re-fetch the status of a finished job to get fresh presigned URLs. The S3
    URLs expire in ~1 hour; calling status again re-issues them. Raises
    :class:`RawDataExportFailed` if the job is no longer SUCCEEDED.
    """
    status = get_export_status(dataset, job_id)
    if status.get("status") != TERMINAL_OK:
        raise RawDataExportFailed(
            f"job_id={job_id} is {status.get('status')}, cannot refresh URLs",
            status=status.get("status") or "UNKNOWN", job_id=job_id,
        )
    return status.get("download_urls") or []


# ── Download (presigned S3 URL — NO x-api-key) ─────────────────────────────
def download_csv(url: str, dest: str | IO[bytes], *, chunk_size: int = _DOWNLOAD_CHUNK,
                 timeout: tuple[int, int] = (10, 300)) -> int:
    """
    Stream a presigned CSV URL to ``dest`` (a path or a binary file object).
    Sends NO auth header — the URL is pre-authorised S3. Streams in ``chunk_size``
    blocks; a week-wide vendor export can be hundreds of MB.

    Returns the number of bytes written.
    """
    own_handle = isinstance(dest, str)
    fh: IO[bytes] = open(dest, "wb") if own_handle else dest  # noqa: SIM115
    written = 0
    try:
        with requests.get(url, stream=True, timeout=timeout) as resp:
            if not resp.ok:
                raise RawDataAPIError(
                    f"download failed: HTTP {resp.status_code} for presigned URL",
                    status_code=resp.status_code,
                )
            for chunk in resp.iter_content(chunk_size=chunk_size):
                if chunk:
                    fh.write(chunk)
                    written += len(chunk)
    finally:
        if own_handle:
            fh.close()
    logger.info("raw-data download complete: %d bytes -> %s",
                written, dest if own_handle else getattr(dest, "name", "<stream>"))
    return written


def iter_csv(url: str, *, chunk_size: int = _DOWNLOAD_CHUNK,
             timeout: tuple[int, int] = (10, 300)) -> Iterable[bytes]:
    """
    Yield the presigned CSV in ``chunk_size`` blocks without touching disk — for
    proxying straight into a Django ``StreamingHttpResponse``. NO auth header.
    """
    with requests.get(url, stream=True, timeout=timeout) as resp:
        if not resp.ok:
            raise RawDataAPIError(
                f"download failed: HTTP {resp.status_code} for presigned URL",
                status_code=resp.status_code,
            )
        yield from resp.iter_content(chunk_size=chunk_size)
