from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64
import re

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".battery_voltage'

# ---------------------------------------------------------
# Timezone
# ---------------------------------------------------------
IST = timezone(timedelta(hours=5, minutes=30))


# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------
REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")


def validate_registration(reg: str) -> str:
    """Ensure registration numbers are safe."""
    reg = reg.upper()
    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")
    return reg


# ---------------------------------------------------------
# Date Utilities
# ---------------------------------------------------------
def yesterday_ist() -> date:
    """Return yesterday's IST date."""
    return (datetime.now(IST) - timedelta(days=1)).date()


# ---------------------------------------------------------
# Cursor Encoding / Decoding
# ---------------------------------------------------------
def encode_cursor(dt: str, registration: str) -> str:
    """Convert cursor values into base64 string."""
    raw = f"{dt}|{registration}"
    return base64.b64encode(raw.encode()).decode()


def decode_cursor(cursor: str):
    """Decode cursor back into dt and registration_number."""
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

    # Default partition filter (yesterday)
    if not start_date and not end_date:
        filters.append(f"dt = DATE '{yesterday_ist()}'")
    else:
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")
        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")

    # Optional filters
    if registration_number:
        registration_number = validate_registration(registration_number)
        filters.append(f"registration_number = '{registration_number}'")
    if vendor:
        filters.append(f"vendor = '{vendor}'")
    if spv:
        filters.append(f"spv = '{spv}'")

    return filters


# ---------------------------------------------------------
# Endpoint
# ---------------------------------------------------------
@router.get("/battery-voltage")
def get_battery_voltage_temperature(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(200, le=2000, description="Max rows per page"),
):
    """
    Fetch battery voltage and current analytics.

    Features:
    - Partition pruning (dt/vendor/spv)
    - Cursor pagination
    - Athena optimized
    - Default date = yesterday IST
    """

    filters = build_filters(
        registration_number,
        vendor,
        spv,
        start_date,
        end_date,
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

        voltage_min, voltage_max,
        current_min, current_max,

        a_voltage_min, a_voltage_max,
        b_voltage_min, b_voltage_max,
        c_voltage_min, c_voltage_max,

        a_current_min, a_current_max,
        b_current_min, b_current_max,
        c_current_min, c_current_max,

        a_cell_voltage_minimum,
        a_cell_voltage_maximum,
        b_cell_voltage_minimum,
        b_cell_voltage_maximum,
        c_cell_voltage_minimum,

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
        