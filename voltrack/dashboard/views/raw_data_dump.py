"""
Raw Data Dump page (RBAC page code 5001).

Lets a user export raw CSV data — fleet-wide or for one vehicle — for the
``location`` and/or ``bms`` tables over a date range, picking which columns to
include. Which datasets run is driven by the column selection: tick a
geolocation column and a ``location`` job is created; tick a BMS column and a
``bms`` job is created; tick both and both run.

The "Export" click creates a :class:`~dashboard.models.RawDataExport` (+ one
:class:`~dashboard.models.RawDataExportJob` per dataset) and hands it to the
``run_raw_data_export`` Celery task. The page polls ``raw_data_export_status``
for progress; the user is also notified in-app when the dump is ready, and
downloads each CSV through ``raw_data_export_download`` (which refreshes the
~1h presigned S3 URL if it has expired).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from dashboard.models import RawDataExport, RawDataExportJob, RawLiveDataJob, UserProfile
from dashboard.raw_data_columns import (
    BMS_CAN_RAW_DATA_COLUMNS,
    GEOLOACTION_RAW_DATA_COLUMNS,
    MANDATORY_RAW_DATA_COLUMNS,
    resolve_spv_columns,
)
from dashboard.project_routing import get_default_project_code, normalize_project_code
from dashboard.services import raw_data_service as rds
from dashboard.services import raw_live_data_service as rls
from dashboard.services.vehicle_number_suggestion_service import VehicleNumberSuggestionService
from dashboard.vendor_spv_list import VENDOR_SPV_LIST, VENDOR_SPV_LIST_SOH

logger = logging.getLogger(__name__)

# Geolocation columns are one flat list, same for every SPV. BMS columns are
# SPV-specific (like the Live tab) — ``BMS_CAN_RAW_DATA_COLUMNS`` maps each SPV
# (keys may bundle several, e.g. "MBMT,UMT") to its own column set, since the
# real BMS schema differs per project. The export backend validates `columns`
# against the live table schema, so a column from the wrong table/SPV is a
# hard 400.
_GEO_TABLE = frozenset(GEOLOACTION_RAW_DATA_COLUMNS)

_MANDATORY = list(dict.fromkeys(MANDATORY_RAW_DATA_COLUMNS))

# Minimum gap between two export requests from the same user. Export jobs are
# heavy on the backend (a full CSV pull over the date range), so this stops a
# double-click or an impatient retry from piling up concurrent jobs.
EXPORT_COOLDOWN_SECONDS = 120

# How many past requests the "Recent" table shows, on both tabs (initial page
# load and the polled refresh).
RECENT_LIMIT = 5

# Site-wide default weekly request caps for the Raw Data Dump page, per
# feature ("export" = the last-90-days tab, "live" = 24 Hrs Live Data) and
# scope ("total" across both scopes, "vehicle", "fleet"). A user's
# dashboard.models.UserProfile can override any single one of these
# individually (raw_export_max_total_per_week etc.) — a blank override falls
# back to the value here, so most users need no per-user row at all.
RAW_DATA_LIMITS = {
    "export": {"total": 10, "vehicle": 8, "fleet": 3},
    "live": {"total": 15, "vehicle": 10, "fleet": 5},
}

# Cap on how many registration numbers can go in one 24 Hrs Live Data
# vehicle-scope request (the comma-separated field). Independent of the
# weekly request-count quota above -- this limits the size of a single
# request, not how many requests a user can make.
LIVE_MAX_VEHICLES_PER_REQUEST = 5


def _can_fleet_live(user) -> bool:
    """Whole-fleet 24 Hrs Live Data pulls are heavy (every vehicle, every
    dataset) -- reserve them for superusers. ``is_staff`` alone (Django admin
    access) is much broader than "admin" in this app's sense and is granted
    to plenty of regular users, so it's not a safe gate here. Everyone else
    is limited to vehicle-scope requests of up to
    LIVE_MAX_VEHICLES_PER_REQUEST plates."""
    return bool(user.is_superuser)


def _can_fleet_export(user) -> bool:
    """Entire-fleet 90-day raw data exports are admin-only (superusers), like the 24 Hrs Live Data
    fleet option. Everyone else can export single vehicles only."""
    return bool(user.is_superuser)


def _bms_table_for(spv: str) -> frozenset[str]:
    """This SPV's BMS column set, or empty if it has no mapping."""
    cols = resolve_spv_columns(BMS_CAN_RAW_DATA_COLUMNS, spv)
    return frozenset(cols) if cols else frozenset()


def _allowed_columns_for(dataset: str, spv: str) -> frozenset[str]:
    return _GEO_TABLE if dataset == RawDataExportJob.Dataset.LOCATION else _bms_table_for(spv)


def _mandatory_for_dataset(dataset: str, spv: str) -> list[str]:
    """Mandatory columns are only forced onto a dataset when that table
    actually has them: `registration_number`/`gps_time` exist on location
    only, `spv` on BMS (per-SPV) only. Forcing all three onto both jobs is
    what used to put location columns in the BMS call."""
    table = _allowed_columns_for(dataset, spv)
    return [c for c in _MANDATORY if c in table]


_DATASET_VENDOR_TABLE = {
    RawDataExportJob.Dataset.LOCATION: VENDOR_SPV_LIST,
    RawDataExportJob.Dataset.BMS: VENDOR_SPV_LIST_SOH,
}


def _selectable(columns: list[str]) -> list[str]:
    """Drop the always-included mandatory columns from a picker list."""
    mandatory = set(_MANDATORY)
    seen: set[str] = set()
    out: list[str] = []
    for col in columns:
        if col in mandatory or col in seen:
            continue
        seen.add(col)
        out.append(col)
    return out


# Tokens that should stay upper-case in the human-friendly column labels.
_COLUMN_ACRONYMS = {
    "soc", "soh", "hvil", "gps", "id", "spv", "vcu", "hves1", "hves2", "obd",
}


def _humanize(col: str) -> str:
    """`a_battery_pack_soc` -> `A Battery Pack SOC` (display only; the checkbox
    value stays the real column name)."""
    words = []
    for w in col.replace("_", " ").split():
        words.append(w.upper() if w.lower() in _COLUMN_ACRONYMS else w[:1].upper() + w[1:])
    return " ".join(words)


def _labeled(columns: list[str]) -> list[dict]:
    return [{"value": c, "label": _humanize(c)} for c in columns]


def _cooldown_response(user, feature: str) -> JsonResponse | None:
    """
    ``None`` if ``user`` may start a new (feature) request now; otherwise the
    429 JSON response to return as-is. Enforced server-side (not just in the
    UI) since the UI-only version is trivially bypassed by re-submitting the
    form. ``feature`` is "export" (last-90-days tab) or "live" (24 Hrs Live
    Data tab) -- each has its own independent cooldown clock, same as their
    weekly quotas are independent (see ``_limit_response``).
    """
    model = RawDataExport if feature == "export" else RawLiveDataJob
    noun = "export" if feature == "export" else "build"
    last = (
        model.objects.filter(user=user)
        .order_by("-created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    if last is None:
        return None
    elapsed = (timezone.now() - last).total_seconds()
    remaining = EXPORT_COOLDOWN_SECONDS - elapsed
    if remaining <= 0:
        return None
    remaining = int(remaining) + 1  # round up so the client never polls early
    return JsonResponse(
        {
            "success": False,
            "cooldown": True,
            "retry_after_seconds": remaining,
            "errors": [
                f"Please wait {remaining}s before starting another {noun} — "
                "the previous request is still settling on the server."
            ],
        },
        status=429,
    )


def _week_start(now=None) -> datetime:
    """Monday 00:00, local time, of the week containing ``now``."""
    local = timezone.localtime(now or timezone.now())
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days=midnight.weekday())


def _effective_limit(user, feature: str, kind: str) -> int:
    """
    The weekly request cap for (user, feature, kind) -- kind is one of
    "total", "vehicle", "fleet". A per-user override on their UserProfile
    wins when set; otherwise falls back to RAW_DATA_LIMITS.
    """
    profile = getattr(user, "profile", None)
    override = getattr(profile, f"raw_{feature}_max_{kind}_per_week", None) if profile else None
    return override if override is not None else RAW_DATA_LIMITS[feature][kind]


def _quota_snapshot(user, feature: str) -> dict:
    """
    This week's usage vs. limit for ``user`` on ``feature`` ("export"/"live"),
    for all three kinds -- ``{"total": {"used", "limit"}, "vehicle": {...},
    "fleet": {...}}``. Backs both the pre-flight check in ``_limit_response``
    and the quota display on the page (initial render + polled refresh).
    """
    model = RawDataExport if feature == "export" else RawLiveDataJob
    qs = model.objects.filter(user=user, created_at__gte=_week_start())
    total_used = qs.count()
    vehicle_used = qs.filter(scope="vehicle").count()
    fleet_used = qs.filter(scope="fleet").count()
    return {
        "total": {"used": total_used, "limit": _effective_limit(user, feature, "total")},
        "vehicle": {"used": vehicle_used, "limit": _effective_limit(user, feature, "vehicle")},
        "fleet": {"used": fleet_used, "limit": _effective_limit(user, feature, "fleet")},
    }


_QUOTA_EXCEEDED_MESSAGE = (
    "Your weekly quota limit is over for this week. Contact your supervisor "
    "if this needs to be increased."
)


def _limit_response(user, feature: str, scope: str) -> JsonResponse | None:
    """
    ``None`` if ``user`` may start a new (feature, scope) request now;
    otherwise the 429 JSON response to return as-is. Checks the weekly total
    cap first, then the scope-specific (vehicle/fleet) cap -- whichever is
    hit is reported. ``feature`` is "export" or "live"; ``scope`` is
    "vehicle" or "fleet" (matches RawDataExport.Scope / RawLiveDataJob.Scope).
    """
    snapshot = _quota_snapshot(user, feature)
    if snapshot["total"]["used"] >= snapshot["total"]["limit"]:
        return JsonResponse(
            {"success": False, "limit_reached": True, "errors": [_QUOTA_EXCEEDED_MESSAGE]},
            status=429,
        )
    if snapshot[scope]["used"] >= snapshot[scope]["limit"]:
        return JsonResponse(
            {"success": False, "limit_reached": True, "errors": [_QUOTA_EXCEEDED_MESSAGE]},
            status=429,
        )
    return None


def _active_spv(request) -> str | None:
    """The user's selected project == the SPV for the export API."""
    return (
        normalize_project_code(request.session.get("selected_project"))
        or get_default_project_code()
    )


def _vendor_for(spv: str, dataset: str) -> str | None:
    """Data source for (spv, dataset), from the vendor/SPV maps. Lower-cased."""
    key = (spv or "").upper()
    table = _DATASET_VENDOR_TABLE.get(dataset, VENDOR_SPV_LIST)
    vendors = table.get(key) or VENDOR_SPV_LIST.get(key)
    return vendors[0].lower() if vendors else None


def _clean_columns(raw: list[str], allowed: frozenset[str]) -> tuple[list[str], list[str]]:
    """Split a submitted column list into (accepted, rejected-unknown)."""
    accepted, rejected = [], []
    for col in dict.fromkeys(c.strip() for c in raw if c and c.strip()):
        (accepted if col in allowed else rejected).append(col)
    return accepted, rejected


def _job_view(job: RawDataExportJob) -> dict:
    ready = job.status == RawDataExportJob.Status.SUCCEEDED and bool(job.download_urls)
    return {
        "dataset": job.dataset,
        "vendor": job.vendor,
        "status": job.status,
        "status_display": job.get_status_display(),
        "error": job.error,
        "data_scanned_mb": job.data_scanned_mb,
        "columns": job.columns,
        "job_id": job.id,
        "files": [
            {
                "index": i,
                "name": f.get("file") or f"{job.dataset}_{i + 1}.csv",
                "size_mb": f.get("size_mb"),
                # Page JS turns this into "<current path>export/download/<query>"
                # so it stays project-prefixed.
                "download_query": f"?job={job.id}&file={i}",
            }
            for i, f in enumerate(job.download_urls or [])
        ],
        "urls_expired": job.urls_expired,
        "ready": ready,
    }


def _export_view(export: RawDataExport) -> dict:
    return {
        "export_id": export.id,
        "scope": export.scope,
        "registration_number": export.registration_number,
        "vendor": export.vendor,
        "spv": export.spv,
        "start_date": export.start_date.isoformat(),
        "end_date": export.end_date.isoformat(),
        "datasets": export.datasets,
        "status": export.status,
        "status_display": export.get_status_display(),
        "error": export.error,
        "is_terminal": export.is_terminal,
        "created_at": timezone.localtime(export.created_at).isoformat(),
        "jobs": [_job_view(j) for j in export.jobs.all()],
    }


def _live_job_view(job) -> dict:
    return {
        "job_id": job.id,
        "scope": job.scope,
        "registration_number": job.registration_number,
        "spv": job.spv,
        "datasets": job.datasets,
        "status": job.status,
        "status_display": job.get_status_display(),
        "error": job.error,
        "row_count": job.row_count,
        "truncated": job.truncated,
        "is_terminal": job.is_terminal,
        "ready": job.ready,
        "file_name": job.file_name,
        "created_at": timezone.localtime(job.created_at).isoformat(),
    }


def _live_columns_for(dataset: str, spv: str) -> dict:
    """
    Live (TWINS) columns for one SPV + dataset, split into the always-included
    mandatory ones and the user-selectable rest. Empty ``allowed`` means this
    SPV has no live column mapping for that dataset.
    """
    try:
        allowed = rls.resolve_live_columns(dataset, spv)
    except rls.RawLiveDataError:
        return {"allowed": [], "mandatory": [], "selectable": []}
    mandatory = [c for c in _MANDATORY if c in allowed]
    selectable = [c for c in allowed if c not in mandatory]
    return {
        "allowed": allowed,
        "mandatory": _labeled(mandatory),
        "selectable": _labeled(selectable),
    }


# ── Page ───────────────────────────────────────────────────────────────────
@login_required
def raw_data_dump(request):
    """Render the Raw Data Dump form + this user's recent exports."""
    spv = _active_spv(request)
    live_points = _live_columns_for("points", spv)
    live_obd = _live_columns_for("obd", spv)
    bms_cols_for_spv = resolve_spv_columns(BMS_CAN_RAW_DATA_COLUMNS, spv) or []
    # Geolocation and BMS mandatory columns overlap heavily (registration_number,
    # gps_time, spv, ...) - show the union once above both tables instead of
    # repeating the same "Always included" line under each one.
    live_mandatory = list(
        {c["value"]: c for c in (live_points["mandatory"] + live_obd["mandatory"])}.values()
    )
    context = {
        "title": "Raw Data Dump",
        "focus_export_id": (request.GET.get("export") or "").strip(),
        "focus_live_job_id": (request.GET.get("live_job") or "").strip(),
        "mandatory_columns": _labeled(_MANDATORY),
        "bms_columns": _labeled(_selectable(bms_cols_for_spv)),
        "bms_columns_available": bool(bms_cols_for_spv),
        "geo_columns": _labeled(_selectable(GEOLOACTION_RAW_DATA_COLUMNS)),
        "active_spv": spv,
        "max_span_days": rds.MAX_SPAN_DAYS,
        "max_lookback_days": rds.MAX_LOOKBACK_DAYS,
        "export_cooldown_seconds": EXPORT_COOLDOWN_SECONDS,
        # 24 Hrs Live Data tab
        "live_points_columns": live_points["selectable"],
        "live_obd_columns": live_obd["selectable"],
        "live_mandatory_columns": live_mandatory,
        "live_points_available": bool(live_points["allowed"]),
        "live_obd_available": bool(live_obd["allowed"]),
        "live_max_vehicles": LIVE_MAX_VEHICLES_PER_REQUEST,
        "can_fleet_live": _can_fleet_live(request.user),
        "can_fleet_export": _can_fleet_export(request.user),
        "recent_exports": (
            RawDataExport.objects
            .filter(user=request.user)
            .prefetch_related("jobs")[:RECENT_LIMIT]
        ),
        "export_quota": _quota_snapshot(request.user, "export"),
        "live_quota": _quota_snapshot(request.user, "live"),
    }
    return render(request, "dashboard/raw_data_dump.html", context)


@login_required
@require_GET
def raw_data_quota(request):
    """This user's current weekly quota usage for both tabs. Polled after a
    successful submit so the displayed numbers update without a page reload."""
    return JsonResponse({
        "success": True,
        "export": _quota_snapshot(request.user, "export"),
        "live": _quota_snapshot(request.user, "live"),
    })


# ── 24 Hrs Live Data — start (POST), same background-job flow as Export ────
@login_required
@require_POST
def raw_live_data_start(request):
    """
    Validate the live-data form, create a :class:`RawLiveDataJob`, and hand it
    to ``run_raw_live_export`` in the background. The user can switch pages —
    a notification (with a download link) fires when the .xlsx is ready.
    """
    cooldown_response = _cooldown_response(request.user, "live")
    if cooldown_response is not None:
        return cooldown_response

    spv = _active_spv(request)
    if not spv:
        return JsonResponse({"success": False, "errors": ["No active project."]}, status=400)

    scope = (request.POST.get("scope") or "fleet").strip().lower()
    if scope not in {RawLiveDataJob.Scope.FLEET, RawLiveDataJob.Scope.VEHICLE}:
        return JsonResponse(
            {"success": False, "errors": ["scope must be 'fleet' or 'vehicle'"]},
            status=400,
        )
    if scope == RawLiveDataJob.Scope.FLEET and not _can_fleet_live(request.user):
        return JsonResponse(
            {"success": False, "errors": ["Entire-fleet export is admin-only."]},
            status=403,
        )
    # Early, unlocked check so a quota-exhausted user sees that message
    # immediately rather than a generic form error further down. The
    # authoritative, race-safe check happens again under lock right before
    # the job is created (see below).
    limit_response = _limit_response(request.user, "live", scope)
    if limit_response is not None:
        return limit_response

    reg = (request.POST.get("registration_number") or "").strip()
    if scope == "vehicle" and not reg:
        return JsonResponse(
            {"success": False, "errors": ["Enter at least one registration number."]},
            status=400,
        )
    if scope != "vehicle":
        reg = ""
    elif reg:
        # Each plate once, upper-case, no stray spaces: this exact text is what TWINS is asked for.
        entries = list(dict.fromkeys(r.strip().upper() for r in reg.split(",") if r.strip()))
        reg = ",".join(entries)
        if len(entries) > LIVE_MAX_VEHICLES_PER_REQUEST:
            return JsonResponse(
                {
                    "success": False,
                    "errors": [
                        f"You can add up to {LIVE_MAX_VEHICLES_PER_REQUEST} vehicles "
                        "at a time."
                    ],
                },
                status=400,
            )
        unknown = [
            r for r in entries
            if not VehicleNumberSuggestionService.validate_vehicle_exists(r, spv)
        ]
        if unknown:
            return JsonResponse(
                {
                    "success": False,
                    "errors": [
                        f"not a vehicle in the currently selected project: {', '.join(unknown)}"
                    ],
                },
                status=400,
            )

    # Time window: "last24" sends nothing; "custom" is clamped to [now-24h, now]
    # (mirrors the min/max on the date/time pickers — enforced again here so a
    # bypassed or hand-crafted request can't ask for a window outside it).
    if (request.POST.get("time_mode") or "last24").strip().lower() == "custom":
        start_time = rls.to_twins_ts(request.POST.get("start_time"), assume_ist=True)
        end_time = rls.to_twins_ts(request.POST.get("end_time"), assume_ist=True)
        if not start_time or not end_time:
            return JsonResponse(
                {"success": False, "errors": ["Pick both a start and end date/time."]},
                status=400,
            )
        if start_time >= end_time:
            return JsonResponse(
                {"success": False, "errors": ["End must be after start."]}, status=400,
            )
        window_start, window_end = rls.default_window(tolerance_minutes=5)
        if start_time < window_start or end_time > window_end:
            return JsonResponse(
                {"success": False,
                 "errors": ["Custom range must be within the last 24 hours."]},
                status=400,
            )
    else:
        start_time = end_time = ""

    requested = {
        "points": request.POST.getlist("points_columns"),
        "obd": request.POST.getlist("obd_columns"),
    }
    datasets: list[str] = []
    columns_by_dataset: dict[str, list[str]] = {}
    for dataset, picked in requested.items():
        if not picked:
            continue
        try:
            allowed = rls.resolve_live_columns(dataset, spv)
        except rls.RawLiveDataError as exc:
            return JsonResponse({"success": False, "errors": [str(exc)]}, status=400)
        mandatory = [c for c in _MANDATORY if c in allowed]
        chosen = [c for c in picked if c in allowed]
        if not chosen:
            return JsonResponse(
                {"success": False,
                 "errors": [f"None of the selected {dataset} columns are valid for {spv}."]},
                status=400,
            )
        if not rls.vendor_for(dataset, spv):
            return JsonResponse(
                {"success": False, "errors": [f"No vendor configured for {spv}."]}, status=400,
            )
        datasets.append(dataset)
        columns_by_dataset[dataset] = list(dict.fromkeys(mandatory + chosen))

    if not datasets:
        return JsonResponse(
            {"success": False, "errors": ["Pick at least one column."]}, status=400,
        )

    # Lock this user's profile row for the quota count-then-create below —
    # otherwise it's a TOCTOU race (see raw_data_export_start for the same
    # pattern). Locking here, right before the create, keeps the window
    # short; everything above is pure validation with no side effects.
    with transaction.atomic():
        UserProfile.objects.select_for_update().get_or_create(user=request.user)

        cooldown_response = _cooldown_response(request.user, "live")     # see the export start
        if cooldown_response is not None:
            return cooldown_response
        limit_response = _limit_response(request.user, "live", scope)
        if limit_response is not None:
            return limit_response

        job = RawLiveDataJob.objects.create(
            user=request.user, scope=scope, registration_number=reg, spv=spv,
            start_time=start_time or "", end_time=end_time or "",
            datasets=datasets, columns=columns_by_dataset,
            status=RawLiveDataJob.Status.PENDING,
        )

    from dashboard.tasks import enqueue_raw_live_export

    task_id = enqueue_raw_live_export(job.id)
    if task_id:
        job.celery_task_id = task_id
        job.save(update_fields=["celery_task_id", "updated_at"])
    logger.info(
        "raw-live job %s queued (task %s) by %s: spv=%s datasets=%s",
        job.id, task_id or "thread", request.user.username, spv, datasets,
    )

    return JsonResponse({"success": True, "job_id": job.id, "job": _live_job_view(job)})


@login_required
@require_GET
def raw_live_data_status(request):
    """JSON snapshot of one live job (``?job=<id>``) or the caller's recent list."""
    job_id = request.GET.get("job")
    if job_id:
        try:
            job = RawLiveDataJob.objects.get(pk=job_id, user=request.user)
        except (RawLiveDataJob.DoesNotExist, ValueError):
            raise Http404("job not found")
        return JsonResponse({"success": True, "job": _live_job_view(job)})

    jobs = RawLiveDataJob.objects.filter(user=request.user)[:RECENT_LIMIT]
    return JsonResponse({"success": True, "jobs": [_live_job_view(j) for j in jobs]})


@login_required
@require_GET
def raw_live_data_download(request):
    """Stream the finished .xlsx for one live job (``?job=<id>``)."""
    try:
        job = RawLiveDataJob.objects.get(pk=request.GET.get("job"), user=request.user)
    except (RawLiveDataJob.DoesNotExist, ValueError, TypeError):
        raise Http404("job not found")
    if not job.ready:
        raise Http404("file not ready yet")

    from django.core.files.storage import default_storage

    if not default_storage.exists(job.file_path):
        raise Http404("file is no longer available")

    resp = StreamingHttpResponse(
        default_storage.open(job.file_path, "rb"),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    filename = job.file_name or f"live24h_{job.id}.xlsx"
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


# ── Start (POST) ───────────────────────────────────────────────────────────
@login_required
@require_POST
def raw_data_export_start(request):
    """
    Validate the form, create the export + per-dataset jobs, and enqueue the
    polling task. Returns JSON.
    """
    cooldown_response = _cooldown_response(request.user, "export")
    if cooldown_response is not None:
        return cooldown_response

    errors: list[str] = []

    can_fleet = _can_fleet_export(request.user)
    scope = (request.POST.get("scope") or ("fleet" if can_fleet else "vehicle")).strip().lower()
    if scope not in {RawDataExport.Scope.FLEET, RawDataExport.Scope.VEHICLE}:
        errors.append("scope must be 'fleet' or 'vehicle'")
    elif scope == RawDataExport.Scope.FLEET and not can_fleet:
        return JsonResponse(
            {"success": False, "errors": ["Entire-fleet export is admin-only."]},
            status=403,
        )
    else:
        # Early, unlocked check so a quota-exhausted user sees that message
        # immediately rather than a generic form error further down. The
        # authoritative, race-safe check happens again under lock right
        # before the export/job rows are created (see below).
        limit_response = _limit_response(request.user, "export", scope)
        if limit_response is not None:
            return limit_response
    registration_number = (request.POST.get("registration_number") or "").strip()
    if scope == RawDataExport.Scope.VEHICLE and not registration_number:
        errors.append("registration_number is required for a single-vehicle export")
    if scope == RawDataExport.Scope.FLEET:
        registration_number = ""

    start_date = (request.POST.get("start_date") or "").strip()
    end_date = (request.POST.get("end_date") or "").strip()

    spv = _active_spv(request)
    if not spv:
        errors.append("no active project/SPV selected")
    elif spv.lower() not in rds.SPVS:
        errors.append(f"project '{spv}' is not exportable")

    if (
        scope == RawDataExport.Scope.VEHICLE
        and registration_number
        and spv
        and not VehicleNumberSuggestionService.validate_vehicle_exists(registration_number, spv)
    ):
        errors.append(
            f"'{registration_number}' is not a vehicle in the currently selected project"
        )

    # Column selection decides which datasets run. BMS columns are SPV-specific.
    raw_geo = request.POST.getlist("location_columns")
    raw_bms = request.POST.getlist("bms_columns")
    geo_cols, geo_bad = _clean_columns(raw_geo, _GEO_TABLE)
    bms_cols, bms_bad = _clean_columns(raw_bms, _bms_table_for(spv))
    if geo_bad:
        errors.append(f"unknown location columns: {', '.join(geo_bad)}")
    if bms_bad:
        errors.append(f"unknown BMS columns: {', '.join(bms_bad)}")

    wanted: dict[str, list[str]] = {}
    if geo_cols:
        wanted[RawDataExportJob.Dataset.LOCATION] = geo_cols
    if bms_cols:
        wanted[RawDataExportJob.Dataset.BMS] = bms_cols
    if not wanted:
        errors.append("select at least one column to export")

    # Fail fast on the shared date rules (checked once; identical per dataset).
    if start_date and end_date and not errors:
        probe = rds.ExportParams(
            vendor=next(iter(rds.VENDORS)),  # placeholder; only dates matter here
            start_date=start_date, end_date=end_date,
            spv=spv.lower() if spv else None,
        )
        try:
            probe.validate()
        except rds.RawDataValidationError as exc:
            errors.extend(str(exc).split("; "))

    if errors:
        return JsonResponse({"success": False, "errors": errors}, status=400)

    # Resolve a vendor per dataset up front so a missing mapping is a clean error.
    job_specs = []
    for dataset, cols in wanted.items():
        vendor = _vendor_for(spv, dataset)
        if not vendor:
            return JsonResponse(
                {"success": False,
                 "errors": [f"no {dataset} data source configured for {spv}"]},
                status=400,
            )
        mandatory = _mandatory_for_dataset(dataset, spv)
        job_specs.append((dataset, vendor, list(dict.fromkeys(mandatory + cols))))

    # Lock this user's profile row for the rest of the request: the quota
    # count-then-create below is otherwise a TOCTOU race (two concurrent
    # requests near the cap can both read "under limit" and both proceed).
    # Locking here, not earlier, keeps the lock window short -- everything
    # above is pure validation with no side effects worth serializing.
    with transaction.atomic():
        UserProfile.objects.select_for_update().get_or_create(user=request.user)

        # Checked again now that this user's requests are serialized: two submits that arrive
        # together both pass the early check above, and only this one sees the other's new row.
        cooldown_response = _cooldown_response(request.user, "export")
        if cooldown_response is not None:
            return cooldown_response
        limit_response = _limit_response(request.user, "export", scope)
        if limit_response is not None:
            return limit_response

        export = RawDataExport.objects.create(
            user=request.user,
            scope=scope,
            registration_number=registration_number,
            vendor=job_specs[0][1],
            spv=spv.lower(),
            start_date=datetime.strptime(start_date, "%Y-%m-%d").date(),
            end_date=datetime.strptime(end_date, "%Y-%m-%d").date(),
            datasets=[d for d, _, _ in job_specs],
            status=RawDataExport.Status.PENDING,
        )
        for dataset, vendor, columns in job_specs:
            RawDataExportJob.objects.create(
                export=export, dataset=dataset, vendor=vendor, columns=columns,
                status=RawDataExportJob.Status.PENDING,
            )

    from dashboard.tasks import enqueue_raw_data_export

    task_id = enqueue_raw_data_export(export.id)
    if task_id:
        export.celery_task_id = task_id
        export.save(update_fields=["celery_task_id", "updated_at"])
    logger.info(
        "raw-data export %s queued (task %s) by %s: scope=%s spv=%s datasets=%s",
        export.id, task_id or "thread", request.user.username, scope, spv, export.datasets,
    )

    return JsonResponse({
        "success": True,
        "export_id": export.id,
        "task_id": task_id,
        "export": _export_view(export),
    })


# ── Status (GET, polled) ───────────────────────────────────────────────────
@login_required
@require_GET
def raw_data_export_status(request):
    """JSON snapshot of one export (``?export=<id>``) or the caller's recent list."""
    export_id = request.GET.get("export")
    if export_id:
        try:
            export = (
                RawDataExport.objects
                .prefetch_related("jobs")
                .get(pk=export_id, user=request.user)
            )
        except (RawDataExport.DoesNotExist, ValueError):
            raise Http404("export not found")
        return JsonResponse({"success": True, "export": _export_view(export)})

    exports = (
        RawDataExport.objects
        .filter(user=request.user)
        .prefetch_related("jobs")[:RECENT_LIMIT]
    )
    return JsonResponse(
        {"success": True, "exports": [_export_view(e) for e in exports]}
    )


# ── Download (GET, streams the presigned CSV) ──────────────────────────────
@login_required
@require_GET
def raw_data_export_download(request):
    """
    Stream one CSV file for a job (``?job=<id>&file=<index>``). Refreshes the
    presigned URL first if it has expired.
    """
    try:
        job = (
            RawDataExportJob.objects
            .select_related("export")
            .get(pk=request.GET.get("job"), export__user=request.user)
        )
    except (RawDataExportJob.DoesNotExist, ValueError, TypeError):
        raise Http404("job not found")

    if job.status != RawDataExportJob.Status.SUCCEEDED or not job.download_urls:
        raise Http404("no file available for this job yet")

    try:
        index = int(request.GET.get("file", 0))
    except (TypeError, ValueError):
        index = 0
    if not (0 <= index < len(job.download_urls)):
        raise Http404("file index out of range")

    if job.urls_expired:
        try:
            fresh = rds.refresh_download_urls(job.dataset, job.job_id)
            job.download_urls = fresh
            job.urls_expire_at = timezone.now() + timezone.timedelta(minutes=55)
            job.save(update_fields=["download_urls", "urls_expire_at", "updated_at"])
        except rds.RawDataError as exc:
            logger.warning("raw-data download: URL refresh failed for job %s: %s", job.id, exc)
            raise Http404("download link expired and could not be refreshed")

    entry = job.download_urls[index]
    url = entry.get("download_url")
    if not url:
        raise Http404("file has no download URL")

    filename = entry.get("file") or (
        f"{job.export.spv or 'fleet'}_{job.dataset}_"
        f"{job.export.start_date}_{job.export.end_date}.csv"
    )
    resp = StreamingHttpResponse(
        rds.iter_csv(url), content_type="text/csv; charset=utf-8"
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    size = entry.get("size_bytes")
    if size:
        resp["Content-Length"] = str(size)
    return resp
