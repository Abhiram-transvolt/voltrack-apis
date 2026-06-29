from fastapi import APIRouter, Query, HTTPException, Request
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import time
import logging

from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters

router = APIRouter()
athena = AthenaService()
TABLE = '"voltrack_jobs".soc_jump_drop'

# ----------------------
# Timezone
# ----------------------
IST = timezone(timedelta(hours=5, minutes=30))

# ----------------------
# Logging Configuration
# ----------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("soc_jump_drop_api")

# ----------------------
# Validation Utilities
# ----------------------
REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")

def validate_registration(reg: str) -> str:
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

# ----------------------
# Date Utilities
# ----------------------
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

# ----------------------
# Cursor Encoding / Decoding
# ----------------------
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

# ----------------------
# Convert types
# ----------------------
def convert_row_types(row: Dict[str, Any], numeric_fields: List[str], datetime_fields: List[str]=[], date_fields: List[str]=[]) -> Dict[str, Any]:
    new_row = row.copy()
    for f in numeric_fields:
        if f in new_row and new_row[f] is not None:
            new_row[f] = float(new_row[f]) if '.' in str(new_row[f]) else int(new_row[f])
    for f in datetime_fields:
        if f in new_row and new_row[f]:
            new_row[f] = str(new_row[f]) if isinstance(new_row[f], str) else new_row[f].isoformat()
    for f in date_fields:
        if f in new_row and new_row[f]:
            new_row[f] = str(new_row[f]) if isinstance(new_row[f], str) else new_row[f].isoformat()
    return new_row

# ----------------------
# Filter Builder
# ----------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    event_type: Optional[str],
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
        filters.append(f"registration_number = '{validate_registration(registration_number)}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")
    if event_type:
        filters.append(f"event_type = '{event_type}'")
    return filters

# ==========================================================
# SOC JUMP / DROP EVENTS WITH PAGINATION
# ==========================================================
@router.get("/soc-jump-drop")
async def get_soc_jump_drop(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000)
):
    start_api = time.time()
    logger.info(f"Request /soc-jump-drop from {request.client.host}")

    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "registration_number": registration_number,
            "vendor": vendor,
            "spv": spv,
            "event_type": event_type,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "limit": limit,
        }.items() if v is not None
    }
    validate_query_parameters(request, "soc-jump-drop", provided_params)

    filters = build_filters(registration_number, vendor, spv, event_type, start_date, end_date)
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
    where_clause = "WHERE " + " AND ".join(filters) if filters else ""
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
            next_cursor = encode_cursor(str(cursor_row["time_after"]), cursor_row["registration_number"])
            rows = rows[:limit]

        numeric_fields = ["soc_before", "soc_after", "soc_change", "rate_per_minute", "time_delta_seconds"]
        datetime_fields = ["time_before", "time_after", "gps_time_before", "gps_time_after"]
        date_fields = ["dt"]
        rows = [convert_row_types(r, numeric_fields, datetime_fields, date_fields) for r in rows]

        duration_api = round(time.time() - start_api, 3)
        return {
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": duration_api}
        }
    except Exception as e:
        logger.error(f"Error in /soc-jump-drop: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ==========================================================
# VEHICLE ANOMALY HISTORY
# ==========================================================
@router.get("/soc-jump-drop/vehicle-history")
async def vehicle_soc_anomalies(
    request: Request,
    registration_number: str,
    cursor: Optional[str] = None,
    limit: int = Query(200, le=2000)
):
    start_api = time.time()
    registration_number = validate_registration(registration_number)
    logger.info(f"Request /vehicle-history from {request.client.host} for {registration_number}")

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
            next_cursor = encode_cursor(str(cursor_row["time_after"]), cursor_row["registration_number"])
            rows = rows[:limit]

        numeric_fields = ["soc_before", "soc_after", "soc_change", "rate_per_minute", "time_delta_seconds"]
        datetime_fields = ["time_before", "time_after"]
        date_fields = ["dt"]
        rows = [convert_row_types(r, numeric_fields, datetime_fields, date_fields) for r in rows]

        duration_api = round(time.time() - start_api, 3)
        return {
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": duration_api}
        }
    except Exception as e:
        logger.error(f"Error in /vehicle-history: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ==========================================================
# FLEET ANOMALY SUMMARY
# ==========================================================
@router.get("/soc-jump-drop/fleet-summary")
async def fleet_soc_anomalies(request: Request):
    start_api = time.time()
    logger.info(f"Request /fleet-summary from {request.client.host}")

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
        numeric_fields = ["events", "avg_soc_change"]
        results = [convert_row_types(r, numeric_fields) for r in results]

        duration_api = round(time.time() - start_api, 3)
        return {"data": results, "metrics": {"execution_time_seconds": duration_api}}
    except Exception as e:
        logger.error(f"Error in /fleet-summary: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ==========================================================
# EXTREME SOC EVENTS
# ==========================================================
@router.get("/soc-jump-drop/extreme-events")
async def extreme_soc_events(request: Request, threshold: int = Query(20)):
    start_api = time.time()
    logger.info(f"Request /extreme-events from {request.client.host} with threshold {threshold}")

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
        numeric_fields = ["soc_before", "soc_after", "soc_change", "rate_per_minute"]
        datetime_fields = ["time_after"]
        date_fields = ["dt"]
        results = [convert_row_types(r, numeric_fields, datetime_fields, date_fields) for r in results]

        duration_api = round(time.time() - start_api, 3)
        return {"data": results, "metrics": {"execution_time_seconds": duration_api}}
    except Exception as e:
        logger.error(f"Error in /extreme-events: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))