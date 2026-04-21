from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import logging
import time

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".charging_sessions'

# ---------------------------------------------------------
# Timezone
# ---------------------------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------
# Logger Setup
# ---------------------------------------------------------

logger = logging.getLogger("charging_sessions_api")
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter(
    "%(asctime)s - %(levelname)s - %(message)s"
)
handler.setFormatter(formatter)
logger.addHandler(handler)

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

def encode_cursor(start_time: str, registration: str) -> str:
    """Encode cursor values to base64"""
    raw = f"{start_time}|{registration}"
    return base64.b64encode(raw.encode()).decode()


def decode_cursor(cursor: str):
    """Decode cursor back to values"""
    try:
        decoded = base64.b64decode(cursor).decode()
        start_time, reg = decoded.split("|")
        return start_time, reg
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
# Data Type Conversion
# ---------------------------------------------------------

def convert_row_types(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert Athena returned row (all strings) into proper types.
    """
    return {
        "registration_number": row.get("registration_number"),
        "start_time": row.get("start_time"),  # ISO string is fine
        "end_time": row.get("end_time"),
        "duration_seconds": int(row["duration_seconds"]) if row.get("duration_seconds") else None,
        "start_soc": float(row["start_soc"]) if row.get("start_soc") else None,
        "end_soc": float(row["end_soc"]) if row.get("end_soc") else None,
        "soc_gain": float(row["soc_gain"]) if row.get("soc_gain") else None,
        "max_soc": float(row["max_soc"]) if row.get("max_soc") else None,
        "readings_count": int(row["readings_count"]) if row.get("readings_count") else None,
        "merged_sessions_count": int(row["merged_sessions_count"]) if row.get("merged_sessions_count") else None,
        "source": row.get("source"),
        "dt": row.get("dt"),
        "vendor": row.get("vendor"),
        "spv": row.get("spv"),
    }


# ---------------------------------------------------------
# API Endpoint
# ---------------------------------------------------------

@router.get("/charging-sessions")
async def get_charging_sessions(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(200, le=2000, description="Maximum rows per page")
):
    """
    Fetch charging sessions with proper typing, pagination, logging, and metrics.
    """
    start_time_api = time.time()
    client_host = request.client.host

    try:
        filters = build_filters(registration_number, vendor, spv, start_date, end_date)
        cursor_filter = ""

        if cursor:
            cursor_start_time, cursor_reg = decode_cursor(cursor)
            cursor_filter = f"""
            AND (
                start_time < TIMESTAMP '{cursor_start_time}'
                OR (
                    start_time = TIMESTAMP '{cursor_start_time}'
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
            duration_seconds,
            start_soc,
            end_soc,
            soc_gain,
            max_soc,
            readings_count,
            merged_sessions_count,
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

        logger.info(f"{client_host} - Executing Athena query with filters: {filters}")

        rows = athena.execute_query(query)
        rows = [convert_row_types(r) for r in rows]

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]
            next_cursor = encode_cursor(cursor_row["start_time"], cursor_row["registration_number"])
            rows = rows[:limit]

        duration_api = time.time() - start_time_api
        logger.info(f"{client_host} - Retrieved {len(rows)} rows in {duration_api:.3f}s")

        return JSONResponse(
            content={
                "data": rows,
                "pagination": {
                    "limit": limit,
                    "next_cursor": next_cursor,
                    "has_next": has_next
                },
                "metrics": {
                    "execution_time_seconds": round(duration_api, 3)
                }
            }
        )

    except HTTPException as e:
        logger.warning(f"{client_host} - HTTP error: {e.detail}")
        raise e

    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")



        