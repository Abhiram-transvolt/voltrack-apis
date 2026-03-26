from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64
import re

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".soc_jump_drop'

# ---------------------------------------------------------
# Timezone
# ---------------------------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))


# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------

REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")


def validate_registration(reg: str) -> str:
    reg = reg.upper()

    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")

    return reg


# ---------------------------------------------------------
# Date Utilities
# ---------------------------------------------------------

def yesterday_ist() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()


# ---------------------------------------------------------
# Cursor Encoding / Decoding
# ---------------------------------------------------------

def encode_cursor(v1: str, v2: str) -> str:
    raw = f"{v1}|{v2}"
    return base64.b64encode(raw.encode()).decode()


def decode_cursor(cursor: str):
    try:
        decoded = base64.b64decode(cursor).decode()
        v1, v2 = decoded.split("|")
        return v1, v2
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")


# ---------------------------------------------------------
# Filter Builder
# ---------------------------------------------------------

def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    event_type: Optional[str],
    start_date: Optional[date],
    end_date: Optional[date],
) -> List[str]:

    filters = []

    if not start_date and not end_date:
        filters.append(f"dt = DATE '{yesterday_ist()}'")
    else:
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")
        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")

    if registration_number:
        registration_number = validate_registration(registration_number)
        filters.append(f"registration_number = '{registration_number}'")

    if vendor:
        filters.append(f"vendor = '{vendor}'")

    if spv:
        filters.append(f"spv = '{spv}'")

    if event_type:
        filters.append(f"event_type = '{event_type}'")

    return filters


# ==========================================================
# SOC JUMP / DROP EVENTS WITH PAGINATION
# ==========================================================

@router.get("/soc-jump-drop")
def get_soc_jump_drop(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),

    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),

    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000)
):

    filters = build_filters(
        registration_number,
        vendor,
        spv,
        event_type,
        start_date,
        end_date
    )

    cursor_filter = ""

    if cursor:
        cursor_time, cursor_reg = decode_cursor(cursor)

        cursor_filter = f"""
        AND (
            time_after < TIMESTAMP '{cursor_time}'
            OR (
                time_after = TIMESTAMP '{cursor_time}'
                AND registration_number < '{cursor_reg}'
            )
        )
        """

    where_clause = ""
    if filters:
        where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        event_type,
        soc_before,
        soc_after,
        soc_change,
        rate_per_minute,
        time_before,
        time_after,
        gps_time_before,
        gps_time_after,
        time_delta_seconds,
        charging_status,
        source,
        dt,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY time_after DESC, registration_number DESC
    LIMIT {limit + 1}
    """

    try:

        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True

            cursor_row = rows[limit]

            next_cursor = encode_cursor(
                str(cursor_row["time_after"]),
                cursor_row["registration_number"]
            )

            rows = rows[:limit]

        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next
            }
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# VEHICLE ANOMALY HISTORY
# ==========================================================

@router.get("/soc-jump-drop/vehicle-history")
def vehicle_soc_anomalies(
    registration_number: str,
    cursor: Optional[str] = None,
    limit: int = Query(200, le=2000)
):

    registration_number = validate_registration(registration_number)

    filters = [f"registration_number = '{registration_number}'"]

    cursor_filter = ""

    if cursor:
        cursor_time, _ = decode_cursor(cursor)
        cursor_filter = f"AND time_after < TIMESTAMP '{cursor_time}'"

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        event_type,
        soc_before,
        soc_after,
        soc_change,
        rate_per_minute,
        time_before,
        time_after,
        time_delta_seconds,
        charging_status,
        dt,
        vendor,
        spv,
        source
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY time_after DESC
    LIMIT {limit + 1}
    """

    try:

        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True

            cursor_row = rows[limit]

            next_cursor = encode_cursor(
                str(cursor_row["time_after"]),
                cursor_row["registration_number"]
            )

            rows = rows[:limit]

        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next
            }
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# FLEET ANOMALY SUMMARY
# ==========================================================

@router.get("/soc-jump-drop/fleet-summary")
def fleet_soc_anomalies():

    query = f"""
    SELECT
        event_type,
        COUNT(*) AS events,
        AVG(soc_change) AS avg_soc_change
    FROM {TABLE}
    GROUP BY event_type
    """

    try:

        results = athena.execute_query(query)

        return {"data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# EXTREME SOC EVENTS
# ==========================================================

@router.get("/soc-jump-drop/extreme-events")
def extreme_soc_events(
    threshold: int = Query(20)
):

    query = f"""
    SELECT
        registration_number,
        event_type,
        soc_before,
        soc_after,
        soc_change,
        rate_per_minute,
        time_after,
        dt,
        vendor,
        spv,
        source
    FROM {TABLE}
    WHERE ABS(soc_change) >= {threshold}
    ORDER BY ABS(soc_change) DESC
    LIMIT 200
    """

    try:

        results = athena.execute_query(query)

        return {"data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

