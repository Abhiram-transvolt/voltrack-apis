from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64
import re

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".low_soc_sessions'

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

def encode_cursor(value1: str, value2: str) -> str:
    raw = f"{value1}|{value2}"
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

    return filters


# ==========================================================
# DISCHARGE SESSIONS WITH PAGINATION
# ==========================================================

@router.get("/low-soc-sessions")
def get_discharge_sessions(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),

    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),

    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000)
):

    filters = build_filters(
        registration_number,
        vendor,
        spv,
        start_date,
        end_date
    )

    cursor_filter = ""

    if cursor:
        cursor_time, cursor_reg = decode_cursor(cursor)

        cursor_filter = f"""
        AND (
            start_time < TIMESTAMP '{cursor_time}'
            OR (
                start_time = TIMESTAMP '{cursor_time}'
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
        start_time,
        end_time,
        lowest_soc_time,
        start_soc,
        min_soc,
        duration,
        readings_count,
        charging_status,
        source,
        dt,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY start_time DESC, registration_number DESC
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
                str(cursor_row["start_time"]),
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
# CRITICAL LOW SOC EVENTS
# ==========================================================

@router.get("/low-soc-sessions/critical")
def critical_soc_events(
    threshold: int = Query(20),
    vendor: Optional[str] = None,
    spv: Optional[str] = None,

    cursor: Optional[str] = None,
    limit: int = Query(200, le=2000)
):

    filters = [f"min_soc <= {threshold}"]

    if vendor:
        filters.append(f"vendor = '{vendor}'")

    if spv:
        filters.append(f"spv = '{spv}'")

    cursor_filter = ""

    if cursor:
        cursor_soc, cursor_reg = decode_cursor(cursor)

        cursor_filter = f"""
        AND (
            min_soc > {cursor_soc}
            OR (
                min_soc = {cursor_soc}
                AND registration_number > '{cursor_reg}'
            )
        )
        """

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        start_time,
        end_time,
        start_soc,
        min_soc,
        duration,
        readings_count,
        vendor,
        spv,
        source
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY min_soc ASC, registration_number ASC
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
                str(cursor_row["min_soc"]),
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
# FLEET SUMMARY
# ==========================================================

@router.get("/low-soc-sessions/fleet-summary")
def fleet_summary():

    query = f"""
    SELECT
        vendor,
        spv,
        COUNT(*) AS total_sessions,
        AVG(min_soc) AS avg_min_soc,
        MIN(min_soc) AS worst_soc
    FROM {TABLE}
    GROUP BY vendor, spv
    ORDER BY total_sessions DESC
    """

    try:
        results = athena.execute_query(query)
        return {"data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# VEHICLE HISTORY
# ==========================================================

@router.get("/low-soc-sessions/vehicle-history")
def vehicle_history(
    registration_number: str,
    cursor: Optional[str] = None,
    limit: int = Query(200, le=2000)
):

    registration_number = validate_registration(registration_number)

    filters = [f"registration_number = '{registration_number}'"]

    cursor_filter = ""

    if cursor:
        cursor_time, _ = decode_cursor(cursor)
        cursor_filter = f"AND start_time < TIMESTAMP '{cursor_time}'"

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        start_time,
        end_time,
        start_soc,
        min_soc,
        duration,
        readings_count,
        vendor,
        spv,
        source
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY start_time DESC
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
                str(cursor_row["start_time"]),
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