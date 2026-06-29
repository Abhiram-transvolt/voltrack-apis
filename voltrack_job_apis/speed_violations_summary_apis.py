from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import logging
import time

from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters

router = APIRouter()
athena = AthenaService()

# ==========================================================
# TABLE
# ==========================================================

TABLE = '"voltrack_jobs".speed_violations_summary'

# ==========================================================
# TIMEZONE
# ==========================================================

IST = timezone(timedelta(hours=5, minutes=30))

# ==========================================================
# LOGGER
# ==========================================================

logger = logging.getLogger("speed_violations_api")
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)

# ==========================================================
# VALIDATION
# ==========================================================

REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")


def validate_registration(reg: str) -> str:
    reg = reg.upper()

    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")

    return reg

# ==========================================================
# Vendor Mapping
# ==========================================================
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


# ==========================================================
# Source Default Mapping
# ==========================================================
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

# ==========================================================
# DATE UTIL
# ==========================================================

def yesterday_ist() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()

# ==========================================================
# CURSOR
# ==========================================================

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

# ==========================================================
# FILTERS
# ==========================================================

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
        filters.append(
            f"registration_number = '{validate_registration(registration_number)}'"
        )

    if vendor:
        filters.append(f"vendor = '{vendor}'")

    if spv:
        filters.append(f"spv = '{spv}'")

    return filters

# ==========================================================
# SAFE TYPE HELPERS
# ==========================================================

def safe_float(value):
    try:
        return float(value)
    except:
        return None


def safe_int(value):
    try:
        return int(value)
    except:
        return None


def parse_duration(value):
    """
    Handles:
    - numeric seconds
    - HH:MM:SS format
    """
    if value is None:
        return None

    # already numeric
    try:
        return float(value)
    except:
        pass

    # HH:MM:SS
    try:
        parts = value.split(":")
        if len(parts) == 3:
            h, m, s = parts
            return int(h) * 3600 + int(m) * 60 + int(s)
    except:
        return None

    return None

# ==========================================================
# ROW CONVERSION
# ==========================================================

def convert_row_types(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "registration_number": row.get("registration_number"),
        "start_time": row.get("start_time"),
        "end_time": row.get("end_time"),

        "duration": parse_duration(row.get("duration")),

        "start_speed": safe_float(row.get("start_speed")),
        "max_speed": safe_float(row.get("max_speed")),
        "max_speed_time": row.get("max_speed_time"),

        "latitude": safe_float(row.get("latitude")),
        "longitude": safe_float(row.get("longitude")),

        "gps_time": row.get("gps_time"),
        "readings_count": safe_int(row.get("readings_count")),
        "speed_threshold": safe_float(row.get("speed_threshold")),

        "source": row.get("source"),
        "dt": row.get("dt"),
        "vendor": row.get("vendor"),
        "spv": row.get("spv"),
    }

# ==========================================================
# API
# ==========================================================

@router.get("/speed-violations")
async def get_speed_violations(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000)
):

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
        validate_query_parameters(request, "speed-violations-summary", provided_params)
        
        # Filters
        filters = build_filters(
            registration_number,
            vendor,
            spv,
            start_date,
            end_date
        )

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        # Cursor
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

        # Query
        query = f"""
        SELECT
            registration_number,
            start_time,
            end_time,
            duration,
            start_speed,
            max_speed,
            max_speed_time,
            latitude,
            longitude,
            gps_time,
            readings_count,
            speed_threshold,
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

        logger.info(f"{client_host} - Executing Athena query with filters: {filters}")

        rows = athena.execute_query(query)
        rows = [convert_row_types(r) for r in rows]

        # Pagination
        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]

            next_cursor = encode_cursor(
                cursor_row["dt"],
                cursor_row["registration_number"]
            )

            rows = rows[:limit]

        duration_api = time.time() - start_time_api

        logger.info(
            f"{client_host} - Retrieved {len(rows)} rows in {duration_api:.3f}s"
        )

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