from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64
import re

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".daily_soh'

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

def encode_cursor(dt: str, registration: str) -> str:
    raw = f"{dt}|{registration}"
    return base64.b64encode(raw.encode()).decode()


def decode_cursor(cursor: str):
    try:
        decoded = base64.b64decode(cursor).decode()
        dt, reg = decoded.split("|")
        return dt, reg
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

    # Default partition behavior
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
# DAILY SOH DATA WITH CURSOR PAGINATION
# ==========================================================

@router.get("/daily-soh")
def get_daily_soh(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),

    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),

    cursor: Optional[str] = Query(None, description="Pagination cursor"),

    limit: int = Query(200, le=2000)
):
    """
    Fetch daily SOH records.
    Default: yesterday IST if no dates provided.
    """

    filters = build_filters(
        registration_number,
        vendor,
        spv,
        start_date,
        end_date
    )

    cursor_filter = ""

    if cursor:
        cursor_dt, cursor_reg = decode_cursor(cursor)

        cursor_filter = f"""
        AND (
            dt < DATE '{cursor_dt}'
            OR (
                dt = DATE '{cursor_dt}'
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
        soh,
        odometer,
        health_status,
        source,
        dt,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY dt DESC, registration_number DESC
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
                str(cursor_row["dt"]),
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
# VEHICLE SOH TREND
# ==========================================================

@router.get("/daily-soh/trend")
def soh_trend(
    registration_number: str,
    vendor: Optional[str] = None,
    spv: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None
):

    registration_number = validate_registration(registration_number)

    filters = [f"registration_number = '{registration_number}'"]

    if vendor:
        filters.append(f"vendor = '{vendor}'")

    if spv:
        filters.append(f"spv = '{spv}'")

    if start_date:
        filters.append(f"dt >= DATE '{start_date}'")

    if end_date:
        filters.append(f"dt <= DATE '{end_date}'")

    if not start_date and not end_date:
        filters.append(f"dt = DATE '{yesterday_ist()}'")

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        dt,
        soh,
        odometer,
        source
    FROM {TABLE}
    {where_clause}
    ORDER BY dt
    """

    try:
        results = athena.execute_query(query)

        return {"data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# FLEET HEALTH DISTRIBUTION
# ==========================================================

@router.get("/daily-soh/fleet-health")
def fleet_health(
    vendor: Optional[str] = None,
    spv: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None
):

    filters = []

    if not start_date and not end_date:
        filters.append(f"dt = DATE '{yesterday_ist()}'")

    else:
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")

        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")

    if vendor:
        filters.append(f"vendor = '{vendor}'")

    if spv:
        filters.append(f"spv = '{spv}'")

    where_clause = ""

    if filters:
        where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        health_status,
        COUNT(*) AS vehicles,
        source
    FROM {TABLE}
    {where_clause}
    GROUP BY health_status, source
    """

    try:

        results = athena.execute_query(query)

        return {"data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

