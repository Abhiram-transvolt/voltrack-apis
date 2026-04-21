from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import logging
import time

from fastapi.concurrency import run_in_threadpool
from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".battery_voltage'

# ---------------------------------------------------------
# Logging Setup
# ---------------------------------------------------------
logger = logging.getLogger("battery_voltage_api")
logger.setLevel(logging.INFO)

# ---------------------------------------------------------
# Timezone
# ---------------------------------------------------------
IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------
REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")
SAFE_STRING_REGEX = re.compile(r"^[A-Za-z0-9_\-]+$")


def validate_registration(reg: str) -> str:
    reg = reg.upper()
    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")
    return reg


def validate_safe_string(value: str, field: str) -> str:
    if not SAFE_STRING_REGEX.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid {field}")
    return value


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
# Type Casting (FIX FOR YOUR ISSUE)
# ---------------------------------------------------------
FLOAT_FIELDS = {
    "voltage_min", "voltage_max",
    "current_min", "current_max",
    "a_voltage_min", "a_voltage_max",
    "b_voltage_min", "b_voltage_max",
    "c_voltage_min", "c_voltage_max",
    "a_current_min", "a_current_max",
    "b_current_min", "b_current_max",
    "c_current_min", "c_current_max",
    "a_cell_voltage_minimum", "a_cell_voltage_maximum",
    "b_cell_voltage_minimum", "b_cell_voltage_maximum",
    "c_cell_voltage_minimum"
}

DATE_FIELDS = {"dt"}


def cast_row_types(row: Dict[str, Any]) -> Dict[str, Any]:
    """Convert Athena string results to proper types."""
    new_row = {}

    for key, value in row.items():
        if value is None:
            new_row[key] = None
            continue

        try:
            if key in FLOAT_FIELDS:
                new_row[key] = float(value)
            elif key in DATE_FIELDS:
                new_row[key] = str(value)  # keep ISO string (API friendly)
            else:
                new_row[key] = value
        except Exception:
            new_row[key] = value  # fallback safe

    return new_row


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
        vendor = validate_safe_string(vendor, "vendor")
        filters.append(f"vendor = '{vendor}'")

    if spv:
        spv = validate_safe_string(spv, "spv")
        filters.append(f"spv = '{spv}'")

    return filters


# ---------------------------------------------------------
# Endpoint
# ---------------------------------------------------------
@router.get("/battery-voltage")
async def get_battery_voltage_temperature(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
):
    start_time = time.time()

    try:
        filters = build_filters(
            registration_number, vendor, spv, start_date, end_date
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

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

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

        logger.info(f"Executing Athena query")

        # NON-BLOCKING EXECUTION
        rows = await run_in_threadpool(athena.execute_query, query)

        # TYPE CAST FIX
        rows = [cast_row_types(row) for row in rows]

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

        duration = round(time.time() - start_time, 3)

        # PERFORMANCE LOG
        logger.info({
            "event": "battery_voltage_query",
            "rows_returned": len(rows),
            "has_next": has_next,
            "duration_sec": duration
        })

        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next
            }
        }

    except Exception as e:
        logger.error({
            "event": "battery_voltage_error",
            "error": str(e)
        })
        raise HTTPException(status_code=500, detail="Internal Server Error")

