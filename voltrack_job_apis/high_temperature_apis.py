from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64
import re

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".high_temperature'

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
def encode_cursor(max_temp_time: str, registration: str) -> str:
    raw = f"{max_temp_time}|{registration}"
    return base64.b64encode(raw.encode()).decode()

def decode_cursor(cursor: str):
    try:
        decoded = base64.b64decode(cursor).decode()
        max_temp_time, reg = decoded.split("|")
        return max_temp_time, reg
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")

# ---------------------------------------------------------
# Filter Builder
# ---------------------------------------------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    status: Optional[str],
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

    if status:
        filters.append(f"status = '{status}'")

    return filters

# ==========================================================
# GET HIGH TEMPERATURE RECORDS WITH PAGINATION
# ==========================================================
@router.get("/high-temperature")
def get_high_temperature(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000)
):

    filters = build_filters(
        registration_number,
        vendor,
        spv,
        status,
        start_date,
        end_date
    )

    cursor_filter = ""
    if cursor:
        cursor_time, cursor_reg = decode_cursor(cursor)
        cursor_filter = f"""
        AND (
            max_temp_time < TIMESTAMP '{cursor_time}'
            OR (
                max_temp_time = TIMESTAMP '{cursor_time}'
                AND registration_number < '{cursor_reg}'
            )
        )
        """

    where_clause = ""
    if filters:
        where_clause = "WHERE " + " AND ".join(filters)

    # Full schema columns included
    query = f"""
    SELECT
        registration_number,
        max_temperature,
        min_temperature,
        max_temp_pack_a,
        max_temp_pack_b,
        max_temp_pack_c,
        min_temp_pack_a,
        min_temp_pack_b,
        min_temp_pack_c,
        max_temp_time,
        max_temp_time_pack_a,
        max_temp_time_pack_b,
        max_temp_time_pack_c,
        status,
        high_temp_readings_count,
        high_temp_duration,
        source,
        dt,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY max_temp_time DESC, registration_number DESC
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
                str(cursor_row["max_temp_time"]),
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
# VEHICLE TEMPERATURE TREND
# ==========================================================
@router.get("/high-temperature/trend")
def vehicle_temperature_trend(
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
        max_temperature,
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
# FLEET TEMPERATURE ALERTS
# ==========================================================
@router.get("/high-temperature/alerts")
def fleet_temperature_alerts(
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
        vendor,
        spv,
        source,
        status,
        COUNT(DISTINCT registration_number) AS vehicles
    FROM {TABLE}
    {where_clause}
    GROUP BY vendor, spv, source, status
    ORDER BY vendor, spv, source, status
    """

    try:
        results = athena.execute_query(query)
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ==========================================================
# TOP TEMPERATURE EVENTS
# ==========================================================
@router.get("/high-temperature/top-events")
def top_temperature_events(
    limit: int = Query(200, le=2000),
    spv: Optional[str] = Query(None),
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
    if spv:
        filters.append(f"spv = '{spv}'")

    where_clause = ""
    if filters:
        where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        dt,
        max_temperature,
        source
    FROM {TABLE}
    {where_clause}
    ORDER BY max_temperature DESC
    LIMIT {limit}
    """

    try:
        results = athena.execute_query(query)
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))