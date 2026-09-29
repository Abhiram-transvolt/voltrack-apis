from fastapi import APIRouter, Body, Depends, Query, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import text
from typing import Any, Dict, List, Optional
from datetime import date, datetime, timedelta, timezone
import logging
import re
import secrets
import time

from api_auth_service import get_db
from .parameter_validator import validate_registration_number

router = APIRouter()

logger = logging.getLogger("battery_intervention_log_api")
logger.setLevel(logging.INFO)

# API timestamps are IST. India has no DST, so a fixed +05:30 offset is exact.
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# Fixed set of valid depots. `depot` must name one of these in full — no
# partial/substring matching, unlike alarm_type or rca_category — since a
# short or partial value (e.g. "a") would otherwise match nearly every row.
VENDOR_SPV_LIST = {
    "ULTRATECH",
    "NAGPUR",
    "MBMT",
    "UMT",
    "VECV",
    "STAR_CEMENT",
    "JM_BAXI",
    "GTI",
}


def validate_depot(value: str) -> str:
    """
    Validate `depot` against VENDOR_SPV_LIST, accepting any case.

    Returns the canonical uppercase name for querying. Raises 400 if the
    value doesn't match one exactly. The valid list is deliberately not
    included in the response, so it isn't exposed to a caller probing values.
    """
    normalized = value.strip().upper()
    if normalized not in VENDOR_SPV_LIST:
        raise HTTPException(status_code=400, detail=f"Invalid depot '{value}'.")
    return normalized


# ---------------------------------------------------------
# TIME FILTER PARSING
#
# updated_at is set on every save, including the first one, so filtering on it
# alone catches both newly created and recently edited logs — on creation
# created_at and updated_at hold the same instant.
# ---------------------------------------------------------
DURATION_PATTERN = re.compile(r"^(\d+)([mhd])$", re.IGNORECASE)

DURATION_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def parse_updated_since(value: str) -> datetime:
    """'1h' / '24h' / '7d' -> the timezone-aware cutoff `now - window`."""
    match = DURATION_PATTERN.match(value.strip())
    if not match:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid updated_since '{value}'. Use <number><unit> where unit is "
                f"m (minutes), h (hours) or d (days). Examples: 1m, 1h, 6h, 24h, 7d."
            ),
        )

    amount = int(match.group(1))
    if amount == 0:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid updated_since '{value}'. The duration must be greater than zero.",
        )

    unit = DURATION_UNITS[match.group(2).lower()]
    return datetime.now(IST) - timedelta(**{unit: amount})


def parse_timestamp(value: str, field: str) -> datetime:
    """Parse an ISO-8601 timestamp; a value with no offset is read as IST."""
    raw = value.strip()

    # "+" decodes to a space in a query string, so an unencoded IST offset
    # arrives as "2026-08-13T14:47:22 05:30". Put it back.
    offset = re.search(r"\s(\d{2}:\d{2})$", raw)
    if offset and ":" in raw[: offset.start()]:
        raw = raw[: offset.start()] + "+" + offset.group(1)

    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid {field} '{value}'. Expected an ISO-8601 timestamp, e.g. "
                f"2026-08-13T14:47:22+05:30 or 2026-08-13T09:17:22Z."
            ),
        )

    return parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed


def resolve_time_filters(updated_since, updated_after, updated_before):
    """Validate the time filters and return them as timezone-aware datetimes."""
    if updated_since and updated_after:
        raise HTTPException(
            status_code=400,
            detail=(
                "updated_since and updated_after cannot be used together. Use "
                "updated_since for a rolling window, updated_after to sync from a "
                "known timestamp."
            ),
        )

    since = parse_updated_since(updated_since) if updated_since else None
    after = parse_timestamp(updated_after, "updated_after") if updated_after else None
    before = parse_timestamp(updated_before, "updated_before") if updated_before else None

    if before and (after or since) and before <= (after or since):
        raise HTTPException(
            status_code=400,
            detail="updated_before must be later than the start of the window.",
        )

    return since, after, before


# ---------------------------------------------------------
# CLEAN FUNCTION
# ---------------------------------------------------------
def clean(value):
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


# ---------------------------------------------------------
# Optional-column support
#
# Some deployments haven't run the migration adding
# vehicle_batteryinterventionlog.dtc_event_summary yet. Rather than 500ing,
# probe once (per process) whether the column exists and only select/return
# it when it does.
# ---------------------------------------------------------
_column_exists_cache: Dict[str, bool] = {}


def column_exists(db: Session, table: str, column: str) -> bool:
    cache_key = f"{table}.{column}"
    if cache_key in _column_exists_cache:
        return _column_exists_cache[cache_key]

    exists = db.execute(
        text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = :table AND column_name = :column"
        ),
        {"table": table, "column": column},
    ).first() is not None

    _column_exists_cache[cache_key] = exists
    return exists


def user_dict(row, prefix):
    if row.get(f"{prefix}_id") is None:
        return None
    return {
        "id": row.get(f"{prefix}_id"),
        "username": clean(row.get(f"{prefix}_username")),
        "first_name": clean(row.get(f"{prefix}_first_name")),
        "last_name": clean(row.get(f"{prefix}_last_name")),
        "email": clean(row.get(f"{prefix}_email")),
    }


# ---------------------------------------------------------
# Related child-table fetchers (one-to-many via intervention_id)
# Fetched in bulk for all intervention ids on the page, then
# grouped in Python, to avoid N+1 queries and row multiplication.
# ---------------------------------------------------------
def fetch_attachments(db: Session, intervention_ids):
    if not intervention_ids:
        return {}

    query = text("""
        SELECT
            a.id,
            a.intervention_id,
            a.file,
            a.uploaded_at,
            a.description,
            u.id AS uploaded_by_id,
            u.username AS uploaded_by_username,
            u.first_name AS uploaded_by_first_name,
            u.last_name AS uploaded_by_last_name,
            u.email AS uploaded_by_email
        FROM vehicle_batteryinterventionattachment a
        LEFT JOIN auth_user u ON u.id = a.uploaded_by_id
        WHERE a.intervention_id = ANY(:ids)
        ORDER BY a.uploaded_at DESC
    """)
    rows = db.execute(query, {"ids": intervention_ids}).mappings().all()

    grouped = {}
    for row in rows:
        grouped.setdefault(row["intervention_id"], []).append({
            "id": row.get("id"),
            "file": clean(row.get("file")),
            "uploaded_at": row.get("uploaded_at"),
            "description": clean(row.get("description")),
            "uploaded_by": user_dict(row, "uploaded_by"),
        })
    return grouped


def fetch_capa_actions(db: Session, intervention_ids):
    if not intervention_ids:
        return {}

    query = text("""
        SELECT
            c.id,
            c.intervention_id,
            c.action_type,
            c.action_description,
            c.owner,
            c.due_date,
            c.completion_date,
            c.status,
            c.verification_30_day,
            c.verification_60_day,
            c.verification_90_day,
            c.verification_notes,
            c.requires_change_control,
            c.created_at,
            u.id AS created_by_id,
            u.username AS created_by_username,
            u.first_name AS created_by_first_name,
            u.last_name AS created_by_last_name,
            u.email AS created_by_email
        FROM vehicle_capaaction c
        LEFT JOIN auth_user u ON u.id = c.created_by_id
        WHERE c.intervention_id = ANY(:ids)
        ORDER BY c.due_date ASC
    """)
    rows = db.execute(query, {"ids": intervention_ids}).mappings().all()

    grouped = {}
    for row in rows:
        grouped.setdefault(row["intervention_id"], []).append({
            "id": row.get("id"),
            "action_type": clean(row.get("action_type")),
            "action_description": clean(row.get("action_description")),
            "owner": clean(row.get("owner")),
            "due_date": row.get("due_date"),
            "completion_date": row.get("completion_date"),
            "status": clean(row.get("status")),
            "verification_30_day": clean(row.get("verification_30_day")),
            "verification_60_day": clean(row.get("verification_60_day")),
            "verification_90_day": clean(row.get("verification_90_day")),
            "verification_notes": clean(row.get("verification_notes")),
            "requires_change_control": row.get("requires_change_control"),
            "created_at": row.get("created_at"),
            "created_by": user_dict(row, "created_by"),
        })
    return grouped


def fetch_lessons_learned(db: Session, intervention_ids):
    if not intervention_ids:
        return {}

    query = text("""
        SELECT
            l.id,
            l.intervention_id,
            l.summary,
            l.what_worked_well,
            l.what_failed,
            l.key_insight,
            l.recommendations,
            l.failure_mode_tag,
            l.resolution_approach_tag,
            l.time_to_detect_hours,
            l.time_to_resolve_hours,
            l.recurrence_count,
            l.created_at,
            u.id AS created_by_id,
            u.username AS created_by_username,
            u.first_name AS created_by_first_name,
            u.last_name AS created_by_last_name,
            u.email AS created_by_email
        FROM vehicle_lessonslearned l
        LEFT JOIN auth_user u ON u.id = l.created_by_id
        WHERE l.intervention_id = ANY(:ids)
        ORDER BY l.created_at DESC
    """)
    rows = db.execute(query, {"ids": intervention_ids}).mappings().all()

    grouped = {}
    for row in rows:
        grouped.setdefault(row["intervention_id"], []).append({
            "id": row.get("id"),
            "summary": clean(row.get("summary")),
            "what_worked_well": clean(row.get("what_worked_well")),
            "what_failed": clean(row.get("what_failed")),
            "key_insight": clean(row.get("key_insight")),
            "recommendations": clean(row.get("recommendations")),
            "failure_mode_tag": clean(row.get("failure_mode_tag")),
            "resolution_approach_tag": clean(row.get("resolution_approach_tag")),
            "time_to_detect_hours": row.get("time_to_detect_hours"),
            "time_to_resolve_hours": row.get("time_to_resolve_hours"),
            "recurrence_count": row.get("recurrence_count"),
            "created_at": row.get("created_at"),
            "created_by": user_dict(row, "created_by"),
        })
    return grouped


def fetch_risk_assessments(db: Session, intervention_ids):
    if not intervention_ids:
        return {}

    query = text("""
        SELECT
            r.id,
            r.intervention_id,
            r.hazard_type,
            r.hazard_scope,
            r.likelihood,
            r.severity,
            r.detectability,
            r.rpn_score,
            r.current_controls,
            r.detection_gap,
            r.regulatory_notification_required,
            r.insurance_notification_required,
            r.created_at,
            u.id AS created_by_id,
            u.username AS created_by_username,
            u.first_name AS created_by_first_name,
            u.last_name AS created_by_last_name,
            u.email AS created_by_email
        FROM vehicle_riskassessment r
        LEFT JOIN auth_user u ON u.id = r.created_by_id
        WHERE r.intervention_id = ANY(:ids)
        ORDER BY r.created_at DESC
    """)
    rows = db.execute(query, {"ids": intervention_ids}).mappings().all()

    grouped = {}
    for row in rows:
        grouped.setdefault(row["intervention_id"], []).append({
            "id": row.get("id"),
            "hazard_type": clean(row.get("hazard_type")),
            "hazard_scope": clean(row.get("hazard_scope")),
            "likelihood": row.get("likelihood"),
            "severity": row.get("severity"),
            "detectability": row.get("detectability"),
            "rpn_score": row.get("rpn_score"),
            "current_controls": clean(row.get("current_controls")),
            "detection_gap": clean(row.get("detection_gap")),
            "regulatory_notification_required": row.get("regulatory_notification_required"),
            "insurance_notification_required": row.get("insurance_notification_required"),
            "created_at": row.get("created_at"),
            "created_by": user_dict(row, "created_by"),
        })
    return grouped


# ---------------------------------------------------------
# Filter Builder
# ---------------------------------------------------------
def build_filters(
    issue_id,
    vehicle_number,
    depot,
    status_,
    severity,
    alarm_type,
    team,
    rca_category,
    from_date,
    to_date,
    updated_since=None,
    updated_after=None,
    updated_before=None,
):
    filters = []
    params = {}

    if issue_id:
        filters.append("bil.issue_id = :issue_id")
        params["issue_id"] = issue_id

    if vehicle_number:
        filters.append("bil.vehicle_number = :vehicle_number")
        params["vehicle_number"] = vehicle_number.upper()

    if depot:
        # No wildcards: depot is already validated against VENDOR_SPV_LIST and
        # normalized to uppercase by the caller, so this is an exact match,
        # case-insensitive only against however the value happens to be
        # stored in the database.
        filters.append("bil.depot ILIKE :depot")
        params["depot"] = depot

    if status_:
        filters.append("bil.status ILIKE :status")
        params["status"] = status_

    if severity:
        filters.append("bil.severity ILIKE :severity")
        params["severity"] = severity

    if alarm_type:
        filters.append("bil.alarm_type ILIKE :alarm_type")
        params["alarm_type"] = f"%{alarm_type}%"

    if team:
        filters.append("bil.team ILIKE :team")
        params["team"] = team

    if rca_category:
        filters.append("bil.rca_category ILIKE :rca_category")
        params["rca_category"] = f"%{rca_category}%"

    # Matches logs that were either created OR last updated within the
    # supplied date range, so an old issue that was touched again inside
    # the range still shows up (not just issues first reported in-range).
    if from_date or to_date:
        created_conds = []
        updated_conds = []

        if from_date:
            created_conds.append("bil.created_at::date >= :from_date")
            updated_conds.append("bil.updated_at::date >= :from_date")
            params["from_date"] = from_date

        if to_date:
            created_conds.append("bil.created_at::date <= :to_date")
            updated_conds.append("bil.updated_at::date <= :to_date")
            params["to_date"] = to_date

        filters.append(
            "((" + " AND ".join(created_conds) + ") OR (" + " AND ".join(updated_conds) + "))"
        )

    # Plain comparisons on the bare column so Postgres can use an index on
    # updated_at rather than scanning the table.
    if updated_since:
        filters.append("bil.updated_at >= :updated_since")
        params["updated_since"] = updated_since

    if updated_after:
        filters.append("bil.updated_at > :updated_after")
        params["updated_after"] = updated_after

    if updated_before:
        filters.append("bil.updated_at <= :updated_before")
        params["updated_before"] = updated_before

    return filters, params


# ---------------------------------------------------------
# FULL DETAILS ENDPOINT (with related vehicle + user info)
# ---------------------------------------------------------
@router.get("/battery-intervention-log/full-details")
def get_battery_intervention_log_full(
    request: Request,
    issue_id: Optional[str] = Query(None),
    vehicle_number: Optional[str] = Query(None),
    depot: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    alarm_type: Optional[str] = Query(None),
    team: Optional[str] = Query(None),
    rca_category: Optional[str] = Query(None),
    from_date: Optional[date] = Query(None),
    to_date: Optional[date] = Query(None),
    updated_since: Optional[str] = Query(
        None,
        description="Rolling window on updated_at: 1m, 1h, 6h, 24h, 7d. Not usable with updated_after.",
    ),
    updated_after: Optional[str] = Query(
        None,
        description="ISO-8601 timestamp; returns logs with updated_at greater than this.",
    ),
    updated_before: Optional[str] = Query(
        None,
        description="ISO-8601 timestamp; returns logs with updated_at at or before this.",
    ),
    limit: int = Query(1000, le=10000),
    db: Session = Depends(get_db),
):
    start_time = time.time()

    # Parsed outside the try so validation errors stay 400s instead of being
    # caught by the generic 500 handler below.
    since, after, before = resolve_time_filters(updated_since, updated_after, updated_before)
    time_filtered = any((since, after, before))
    depot = validate_depot(depot) if depot else None

    if from_date and to_date and to_date < from_date:
        raise HTTPException(
            status_code=400,
            detail="to_date must not be earlier than from_date.",
        )

    try:
        filters, params = build_filters(
            issue_id,
            vehicle_number,
            depot,
            status,
            severity,
            alarm_type,
            team,
            rca_category,
            from_date,
            to_date,
            updated_since=since,
            updated_after=after,
            updated_before=before,
        )

        has_dtc_event_summary = column_exists(
            db, "vehicle_batteryinterventionlog", "dtc_event_summary"
        )
        dtc_event_summary_select = (
            "bil.dtc_event_summary," if has_dtc_event_summary else ""
        )

        where_clause = ""
        if filters:
            where_clause = "WHERE " + " AND ".join(filters)

        # Time-filtered callers want the most recently touched logs first;
        # everyone else keeps the existing reporting order.
        order_clause = (
            "ORDER BY bil.updated_at DESC, bil.id DESC"
            if time_filtered
            else "ORDER BY bil.issue_reported_date DESC, bil.id DESC"
        )

        query = text(f"""
        SELECT
            bil.id,
            bil.issue_id,
            bil.issue_reported_date,
            bil.issue_resolved_date,
            bil.vehicle_number,
            bil.alarm_type,
            bil.issue,
            bil.severity,
            bil.cause,
            bil.solution,
            bil.observation,
            bil.preventive_measures,
            bil.depot,
            bil.vehicle_model,
            bil.status,
            bil.resolved_by,
            bil.downtime_hours,
            bil.remarks,
            bil.created_at,
            bil.updated_at,
            bil.project_depot,
            bil.effectiveness_check,
            bil.effectiveness_review_date,
            bil.rca_category,
            bil.affected_quantity,
            bil.asset_tag,
            bil.battery_pack_id_serial_number,
            bil.fault_code,
            bil.owner,
            bil.rca_methodology,
            bil.reinspection_date,
            bil.target_closure_date,
            bil.team,
            {dtc_event_summary_select}

            v.registration_number AS vehicle_registration_number,
            v.project_name AS vehicle_project_name,
            v.company_name AS vehicle_company_name,
            v.vehicle_type AS vehicle_type,
            v.vehicle_category AS vehicle_category,
            v.battery_type AS vehicle_battery_type,
            v.battery_capacity AS vehicle_battery_capacity,

            reported.id AS reported_by_id,
            reported.username AS reported_by_username,
            reported.first_name AS reported_by_first_name,
            reported.last_name AS reported_by_last_name,
            reported.email AS reported_by_email,

            updated.id AS last_updated_by_id,
            updated.username AS last_updated_by_username,
            updated.first_name AS last_updated_by_first_name,
            updated.last_name AS last_updated_by_last_name,
            updated.email AS last_updated_by_email,

            closed.id AS closed_by_id,
            closed.username AS closed_by_username,
            closed.first_name AS closed_by_first_name,
            closed.last_name AS closed_by_last_name,
            closed.email AS closed_by_email

        FROM vehicle_batteryinterventionlog bil
        LEFT JOIN dashboard_vehicle v ON v.registration_number = bil.vehicle_number
        LEFT JOIN auth_user reported ON reported.id = bil.reported_by_id
        LEFT JOIN auth_user updated ON updated.id = bil.last_updated_by_id
        LEFT JOIN auth_user closed ON closed.id = bil.closed_by_id

        {where_clause}

        {order_clause}
        LIMIT :limit
        """)

        params["limit"] = limit

        result = db.execute(query, params)
        rows = result.mappings().all()

        intervention_ids = [row["id"] for row in rows]
        attachments_by_id = fetch_attachments(db, intervention_ids)
        capa_actions_by_id = fetch_capa_actions(db, intervention_ids)
        lessons_learned_by_id = fetch_lessons_learned(db, intervention_ids)
        risk_assessments_by_id = fetch_risk_assessments(db, intervention_ids)

        formatted = [
            {
                "id": row.get("id"),
                "issue_id": clean(row.get("issue_id")),
                "issue_reported_date": row.get("issue_reported_date"),
                "issue_resolved_date": row.get("issue_resolved_date"),
                "vehicle_number": clean(row.get("vehicle_number")),
                "alarm_type": clean(row.get("alarm_type")),
                "issue": clean(row.get("issue")),
                "severity": clean(row.get("severity")),
                "cause": clean(row.get("cause")),
                "solution": clean(row.get("solution")),
                "observation": clean(row.get("observation")),
                "preventive_measures": clean(row.get("preventive_measures")),
                "depot": clean(row.get("depot")),
                "vehicle_model": clean(row.get("vehicle_model")),
                "status": clean(row.get("status")),
                "resolved_by": clean(row.get("resolved_by")),
                "downtime_hours": row.get("downtime_hours"),
                "remarks": clean(row.get("remarks")),
                "created_at": row.get("created_at"),
                "updated_at": row.get("updated_at"),
                "project_depot": clean(row.get("project_depot")),
                "effectiveness_check": clean(row.get("effectiveness_check")),
                "effectiveness_review_date": row.get("effectiveness_review_date"),
                "rca_category": clean(row.get("rca_category")),
                "affected_quantity": row.get("affected_quantity"),
                "asset_tag": clean(row.get("asset_tag")),
                "battery_pack_id_serial_number": clean(row.get("battery_pack_id_serial_number")),
                "fault_code": clean(row.get("fault_code")),
                "owner": clean(row.get("owner")),
                "rca_methodology": clean(row.get("rca_methodology")),
                "reinspection_date": row.get("reinspection_date"),
                "target_closure_date": row.get("target_closure_date"),
                "team": clean(row.get("team")),
                **(
                    {"dtc_event_summary": clean(row.get("dtc_event_summary"))}
                    if has_dtc_event_summary
                    else {}
                ),

                "vehicle": {
                    "registration_number": clean(row.get("vehicle_registration_number")),
                    "project_name": clean(row.get("vehicle_project_name")),
                    "company_name": clean(row.get("vehicle_company_name")),
                    "vehicle_type": clean(row.get("vehicle_type")),
                    "vehicle_category": clean(row.get("vehicle_category")),
                    "battery_type": clean(row.get("vehicle_battery_type")),
                    "battery_capacity": clean(row.get("vehicle_battery_capacity")),
                } if row.get("vehicle_registration_number") else None,

                "reported_by": user_dict(row, "reported_by"),
                "last_updated_by": user_dict(row, "last_updated_by"),
                "closed_by": user_dict(row, "closed_by"),

                "attachments": attachments_by_id.get(row["id"], []),
                "capa_actions": capa_actions_by_id.get(row["id"], []),
                "lessons_learned": lessons_learned_by_id.get(row["id"], []),
                "risk_assessments": risk_assessments_by_id.get(row["id"], []),
            }
            for row in rows
        ]

        duration = round(time.time() - start_time, 3)

        return {
            "data": formatted,
            "count": len(formatted),
            "duration_sec": duration
        }

    except Exception as e:
        # exc_info so the real SQL error reaches the logs; the f405 syntax
        # error above surfaced as a bare "Internal Server Error" without it.
        logger.error("battery-intervention-log full-details failed: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------
# CREATE ENDPOINT
#
# Error contract is deliberately NOT FastAPI's automatic 422 body-validation
# response: the body is accepted as a raw dict and validated by hand, field by
# field, into {"field": ["message", ...]} at 400 — every failure (missing,
# wrong type, bad choice, too long) reported the same way, and every field's
# problems collected together rather than stopping at the first one.
# ---------------------------------------------------------

SEVERITY_CHOICES = {"low", "medium", "high", "critical"}
STATUS_CHOICES = {"open", "in_progress", "under_review", "resolved", "closed"}
EFFECTIVENESS_CHECK_CHOICES = {"pending", "effective", "ineffective"}
RCA_CATEGORY_CHOICES = {"equipment_failure", "human_error", "process_gap", "external_factor"}

DEFAULT_STATUS = "open"
DEFAULT_TEAM = "BFI"
DEFAULT_EFFECTIVENESS_CHECK = "pending"

ISSUE_ID_LENGTH = 6          # matches the varchar(6) column and existing data
ISSUE_ID_MAX_ATTEMPTS = 5    # collisions are rare (16.7M possibilities) but the
                              # UNIQUE constraint means one is still possible


class FieldErrors:
    """Collects every field's validation problems, so the response reports
    all of them in one 400 instead of the caller fixing them one at a time."""

    def __init__(self):
        self.errors: Dict[str, List[str]] = {}

    def add(self, field: str, message: str) -> None:
        self.errors.setdefault(field, []).append(message)

    def add_from_http_exception(self, field: str, exc: HTTPException) -> None:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        self.add(field, detail)


def _get_str(payload: Dict[str, Any], field: str, errors: FieldErrors,
             *, required: bool, max_length: Optional[int] = None,
             default: Optional[str] = None) -> Optional[str]:
    """Extract and validate a string field. Blank/whitespace-only counts as
    absent, matching how this file's own `clean()` treats them on the way out."""
    raw = payload.get(field)

    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if required:
            errors.add(field, "This field is required.")
            return None
        return default

    if not isinstance(raw, str):
        errors.add(field, "Must be a string.")
        return None

    value = raw.strip()
    if max_length is not None and len(value) > max_length:
        errors.add(field, f"Must be at most {max_length} characters (got {len(value)}).")
        return None

    return value


def _get_choice(payload: Dict[str, Any], field: str, choices: set, errors: FieldErrors,
                 *, required: bool, default: Optional[str] = None) -> Optional[str]:
    value = _get_str(payload, field, errors, required=required, default=default)
    if value is None:
        return None
    normalized = value.lower()
    if normalized not in choices:
        errors.add(field, f"Must be one of: {', '.join(sorted(choices))}.")
        return None
    return normalized


def _get_date(payload: Dict[str, Any], field: str, errors: FieldErrors,
               *, required: bool) -> Optional[date]:
    raw = payload.get(field)
    if raw is None or raw == "":
        if required:
            errors.add(field, "This field is required.")
        return None
    if not isinstance(raw, str):
        errors.add(field, "Must be a date string in YYYY-MM-DD format.")
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        errors.add(field, "Must be a valid date in YYYY-MM-DD format.")
        return None


def _get_int(payload: Dict[str, Any], field: str, errors: FieldErrors,
              *, min_value: Optional[int] = None) -> Optional[int]:
    raw = payload.get(field)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        errors.add(field, "Must be an integer.")
        return None
    if min_value is not None and raw < min_value:
        errors.add(field, f"Must be at least {min_value}.")
        return None
    return raw


def _get_float(payload: Dict[str, Any], field: str, errors: FieldErrors) -> Optional[float]:
    raw = payload.get(field)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        errors.add(field, "Must be a number.")
        return None
    return float(raw)


def generate_issue_id() -> str:
    """6 uppercase hex characters — matches the format of existing issue_id
    values in the table (e.g. '9242C7', '5A2034')."""
    return secrets.token_hex(ISSUE_ID_LENGTH // 2).upper()


@router.post("/battery-intervention-log", status_code=status.HTTP_201_CREATED)
def create_battery_intervention_log(
    request: Request,
    payload: Dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
):
    """
    Create a battery intervention log entry in the same table
    `full-details` reads from (`vehicle_batteryinterventionlog`).

    `attachments` is intentionally not accepted here: the attachment row's
    `file` column is a storage path resolved by the Django app's own storage
    backend (S3 or local disk), which this FastAPI service has no visibility
    into. Add attachments through the existing Django-side flow for now.

    `reported_by`, `last_updated_by`, `closed_by` (auth_user foreign keys on
    this table) are also not set here: this endpoint authenticates via an API
    token (tmpl_api_auth), which has no corresponding Django `auth_user` row
    to attribute them to. They stay NULL on creation, same as they would for
    any record with no known human author yet.
    """
    errors = FieldErrors()

    issue_reported_date = _get_date(payload, "issue_reported_date", errors, required=True)

    vehicle_number_raw = _get_str(payload, "vehicle_number", errors, required=True, max_length=20)
    vehicle_number = None
    if vehicle_number_raw is not None:
        try:
            vehicle_number = validate_registration_number(vehicle_number_raw)
        except HTTPException as e:
            errors.add_from_http_exception("vehicle_number", e)

    depot_raw = _get_str(payload, "depot", errors, required=True, max_length=100)
    depot = None
    if depot_raw is not None:
        try:
            depot = validate_depot(depot_raw)
        except HTTPException as e:
            errors.add_from_http_exception("depot", e)

    severity = _get_choice(payload, "severity", SEVERITY_CHOICES, errors, required=True)

    status_value = _get_choice(payload, "status", STATUS_CHOICES, errors,
                                required=False, default=DEFAULT_STATUS)
    team = _get_str(payload, "team", errors, required=False, max_length=50, default=DEFAULT_TEAM)
    project_depot = _get_str(payload, "project_depot", errors, required=False, max_length=100)
    vehicle_model = _get_str(payload, "vehicle_model", errors, required=False, max_length=100)

    # NOT NULL in the database with no default, but optional per this API's
    # contract — an omitted value is stored as "" (empty string), consistent
    # with how this file's own `clean()` already treats "" as null on read.
    alarm_type = _get_str(payload, "alarm_type", errors, required=False, max_length=100, default="")
    issue = _get_str(payload, "issue", errors, required=False, default="")
    cause = _get_str(payload, "cause", errors, required=False, default="")
    solution = _get_str(payload, "solution", errors, required=False, default="")

    battery_pack_id_serial_number = _get_str(payload, "battery_pack_id_serial_number", errors,
                                              required=False, max_length=100)
    asset_tag = _get_str(payload, "asset_tag", errors, required=False, max_length=100)
    affected_quantity = _get_int(payload, "affected_quantity", errors, min_value=0)
    fault_code = _get_str(payload, "fault_code", errors, required=False, max_length=100)
    target_closure_date = _get_date(payload, "target_closure_date", errors, required=False)
    owner = _get_str(payload, "owner", errors, required=False, max_length=100)
    reinspection_date = _get_date(payload, "reinspection_date", errors, required=False)

    # "suggested" values only (per the field spec) — length-checked, not
    # restricted to a fixed choice set the way rca_category is.
    rca_methodology = _get_str(payload, "rca_methodology", errors, required=False, max_length=100)
    rca_category = _get_choice(payload, "rca_category", RCA_CATEGORY_CHOICES, errors, required=False)

    resolved_by = _get_str(payload, "resolved_by", errors, required=False, max_length=100)
    preventive_measures = _get_str(payload, "preventive_measures", errors, required=False)
    observation = _get_str(payload, "observation", errors, required=False)
    downtime_hours = _get_float(payload, "downtime_hours", errors)
    issue_resolved_date = _get_date(payload, "issue_resolved_date", errors, required=False)
    effectiveness_check = _get_choice(payload, "effectiveness_check", EFFECTIVENESS_CHECK_CHOICES,
                                       errors, required=False, default=DEFAULT_EFFECTIVENESS_CHECK)
    remarks = _get_str(payload, "remarks", errors, required=False)

    if errors.errors:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=errors.errors)

    now = datetime.now(IST)

    insert = text("""
        INSERT INTO vehicle_batteryinterventionlog (
            issue_id, issue_reported_date, vehicle_number, depot, severity,
            status, team, project_depot, vehicle_model, alarm_type,
            battery_pack_id_serial_number, asset_tag, affected_quantity,
            fault_code, target_closure_date, owner, reinspection_date,
            issue, cause, rca_methodology, rca_category, solution,
            resolved_by, preventive_measures, observation, downtime_hours,
            issue_resolved_date, effectiveness_check, remarks,
            created_at, updated_at
        ) VALUES (
            :issue_id, :issue_reported_date, :vehicle_number, :depot, :severity,
            :status, :team, :project_depot, :vehicle_model, :alarm_type,
            :battery_pack_id_serial_number, :asset_tag, :affected_quantity,
            :fault_code, :target_closure_date, :owner, :reinspection_date,
            :issue, :cause, :rca_methodology, :rca_category, :solution,
            :resolved_by, :preventive_measures, :observation, :downtime_hours,
            :issue_resolved_date, :effectiveness_check, :remarks,
            :created_at, :updated_at
        )
        RETURNING id, issue_id, status, vehicle_number, severity, issue_reported_date
    """)

    params = {
        "issue_reported_date": issue_reported_date,
        "vehicle_number": vehicle_number,
        "depot": depot,
        "severity": severity,
        "status": status_value,
        "team": team,
        "project_depot": project_depot,
        "vehicle_model": vehicle_model,
        "alarm_type": alarm_type,
        "battery_pack_id_serial_number": battery_pack_id_serial_number,
        "asset_tag": asset_tag,
        "affected_quantity": affected_quantity,
        "fault_code": fault_code,
        "target_closure_date": target_closure_date,
        "owner": owner,
        "reinspection_date": reinspection_date,
        "issue": issue,
        "cause": cause,
        "rca_methodology": rca_methodology,
        "rca_category": rca_category,
        "solution": solution,
        "resolved_by": resolved_by,
        "preventive_measures": preventive_measures,
        "observation": observation,
        "downtime_hours": downtime_hours,
        "issue_resolved_date": issue_resolved_date,
        "effectiveness_check": effectiveness_check,
        "remarks": remarks,
        "created_at": now,
        "updated_at": now,
    }

    for attempt in range(ISSUE_ID_MAX_ATTEMPTS):
        params["issue_id"] = generate_issue_id()
        try:
            row = db.execute(insert, params).one()
            db.commit()
            return JSONResponse(
                status_code=status.HTTP_201_CREATED,
                content={
                    "id": row.id,
                    "issue_id": row.issue_id,
                    "status": row.status,
                    "vehicle_number": row.vehicle_number,
                    "severity": row.severity,
                    "issue_reported_date": row.issue_reported_date.isoformat(),
                },
            )
        except IntegrityError as e:
            db.rollback()
            # Only retry a genuine issue_id collision on the unique index —
            # anything else (a real constraint violation) should surface,
            # not be masked behind repeated retries.
            if "issue_id" in str(e.orig) and attempt < ISSUE_ID_MAX_ATTEMPTS - 1:
                logger.warning("issue_id collision on attempt %d, retrying", attempt + 1)
                continue
            logger.error("battery-intervention-log create failed: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail="Internal Server Error")
        except Exception as e:
            db.rollback()
            logger.error("battery-intervention-log create failed: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail="Internal Server Error")

    # Exhausted all attempts — vanishingly unlikely at 16.7M possible codes,
    # but fail loudly rather than insert a row without a real issue_id.
    logger.error("Could not generate a unique issue_id after %d attempts", ISSUE_ID_MAX_ATTEMPTS)
    raise HTTPException(status_code=500, detail="Internal Server Error")
