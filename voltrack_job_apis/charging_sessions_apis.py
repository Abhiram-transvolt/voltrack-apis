from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import logging
import time

from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters, build_parameter_help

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


def validate_vendor(vendor: Optional[str]) -> Optional[str]:
    """Normalize vendor name to uppercase. Accepts both lower and upper case."""
    if vendor is None:
        return None
    return vendor.lower()


def validate_spv(spv: Optional[str]) -> Optional[str]:
    """Normalize SPV name to uppercase. Accepts both lower and upper case."""
    if spv is None:
        return None
    return spv.upper()


# ---------------------------------------------------------
# Vendor Mapping
# ---------------------------------------------------------
SPV_VENDOR_MAPPING = {
    "intangles": [
        "ULTRATECH",
        "UMT",
        "MBMT",
        "VECV"
    ],
    "eka": [
        "NAGPUR"
    ],
    "propel": [
        "STAR_CEMENT"
    ]
}

# Create reverse mapping from SPV to vendor (case-insensitive)
SPV_TO_VENDOR = {}
for vendor, spvs in SPV_VENDOR_MAPPING.items():
    for spv in spvs:
        SPV_TO_VENDOR[spv.lower()] = vendor


# ---------------------------------------------------------
# Source Default Mapping
# ---------------------------------------------------------
SOURCE_DEFAULTS = {
    "eka": "raw_parsed",
    "intangles": "translated",
    "propel": "raw_parsed"
}

def get_default_source(vendor: Optional[str], spv: Optional[str]) -> Optional[str]:
    """Get default source based on SPV or vendor. Returns None if neither is specified.
    SPV takes precedence over vendor if both are provided."""
    
    # If SPV is specified, find its vendor and use that vendor's default source
    if spv:
        spv_normalized = spv.lower()
        if spv_normalized in SPV_TO_VENDOR:
            vendor_from_spv = SPV_TO_VENDOR[spv_normalized]
            return SOURCE_DEFAULTS.get(vendor_from_spv)
    
    # If vendor is specified, use vendor's default source
    if vendor:
        vendor_normalized = vendor.lower()
        return SOURCE_DEFAULTS.get(vendor_normalized)
    
    return None


# ---------------------------------------------------------
# Date Utilities
# ---------------------------------------------------------

def yesterday_ist() -> date:
    """Return yesterday's IST date."""
    return (datetime.now(IST) - timedelta(days=1)).date()


def validate_date_range(start_date: Optional[date], end_date: Optional[date]) -> tuple:
    """
    Validate start and end dates with strict checking.
    Returns: (start_date, end_date, use_default)
    
    Rules:
    - Both dates must be provided together or neither
    - Neither date can be in the future
    - start_date cannot be greater than end_date
    - If neither provided, defaults to yesterday
    """
    today_ist = datetime.now(IST).date()
    
    # Case 1: No dates → default yesterday
    if not start_date and not end_date:
        y = yesterday_ist()
        return y, y, True

    # Case 2: Only one provided → reject
    if not start_date or not end_date:
        raise HTTPException(
            status_code=400,
            detail="Both start_date and end_date must be provided together"
        )

    # Case 3: start_date is in the future
    if start_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"start_date cannot be in the future (today is {today_ist})"
        )

    # Case 4: end_date is in the future
    if end_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"end_date cannot be in the future (today is {today_ist})"
        )

    # Case 5: Invalid range
    if start_date > end_date:
        raise HTTPException(
            status_code=400,
            detail="start_date cannot be greater than end_date"
        )

    # Case 6: Valid range
    return start_date, end_date, False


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

    # Validate dates with strict checking
    validated_start, validated_end, use_default = validate_date_range(start_date, end_date)
    
    if use_default:
        filters.append(f"dt = DATE '{validated_start}'")
    else:
        filters.append(f"dt BETWEEN DATE '{validated_start}' AND DATE '{validated_end}'")

    # Optional filters
    if registration_number:
        registration_number = validate_registration(registration_number)
        filters.append(f"registration_number = '{registration_number}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")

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
        # Validate query parameters
        provided_params = {
            k: v for k, v in {
                "registration_number": registration_number,
                "vendor": vendor,
                "spv": spv,
                "start_date": start_date,
                "end_date": end_date,
                "cursor": cursor,
                "limit": limit,
            }.items() if v is not None
        }
        validate_query_parameters(request, "charging-sessions", provided_params)
        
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



        