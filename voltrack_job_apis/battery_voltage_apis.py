from fastapi import APIRouter, Query, HTTPException, Request
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import logging
import time

from fastapi.concurrency import run_in_threadpool
from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters, build_parameter_help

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

    # Validate dates with strict checking
    validated_start, validated_end, use_default = validate_date_range(start_date, end_date)
    
    if use_default:
        filters.append(f"dt = DATE '{validated_start}'")
    else:
        filters.append(f"dt BETWEEN DATE '{validated_start}' AND DATE '{validated_end}'")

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
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
):
    start_time = time.time()

    try:
        # Validate query parameters
        provided_params = {
            k: v for k, v in {
                "registration_number": registration_number,
                "vendor": vendor,
                "spv": spv,
                "source": source,
                "start_date": start_date,
                "end_date": end_date,
                "cursor": cursor,
                "limit": limit,
            }.items() if v is not None
        }
        validate_query_parameters(request, "battery-voltage", provided_params)
        
        # Build filters with validated parameters
        filters = build_filters(
            registration_number, vendor, spv, start_date, end_date
        )

        # Apply default source based on SPV or vendor if not explicitly provided
        effective_source = source or get_default_source(vendor, spv)
        if effective_source:
            filters.append(f"source = '{effective_source}'")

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

