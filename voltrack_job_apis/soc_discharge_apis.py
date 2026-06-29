from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import logging
import time

from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".soc_discharge'

IST = timezone(timedelta(hours=5, minutes=30))

# ----------------------
# Logging Configuration
# ----------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("soc_discharge_api")

# ----------------------
# Utilities
# ----------------------
def sanitize(value: str) -> str:
    return value.replace("'", "")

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

def default_date() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()


def validate_date_range(start_date: Optional[str], end_date: Optional[str]) -> tuple:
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
        d = default_date()
        return str(d), str(d), True

    # Case 2: Only one provided → reject
    if not start_date or not end_date:
        raise HTTPException(
            status_code=400,
            detail="Both start_date and end_date must be provided together"
        )

    # Case 3: Parse and validate dates
    try:
        start_parsed = datetime.strptime(start_date, "%Y-%m-%d").date()
        end_parsed = datetime.strptime(end_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Dates must be in YYYY-MM-DD format"
        )

    # Case 4: start_date is in the future
    if start_parsed > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"start_date cannot be in the future (today is {today_ist})"
        )

    # Case 5: end_date is in the future
    if end_parsed > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"end_date cannot be in the future (today is {today_ist})"
        )

    # Case 6: Invalid range
    if start_parsed > end_parsed:
        raise HTTPException(
            status_code=400,
            detail="start_date cannot be greater than end_date"
        )

    # Case 7: Valid range
    return start_date, end_date, False

def convert_row_types(row: Dict[str, Any], numeric_fields: List[str], datetime_fields: List[str]=[], date_fields: List[str]=[]) -> Dict[str, Any]:
    """
    Convert string values from Athena query to proper numeric/date/datetime types
    """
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
# Cursor Helpers
# ----------------------
def encode_cursor(start_time: str, registration: str) -> str:
    raw = f"{start_time}|{registration}"
    return base64.b64encode(raw.encode()).decode()

def decode_cursor(cursor: str):
    try:
        decoded = base64.b64decode(cursor).decode()
        start_time, reg = decoded.split("|")
        return start_time, reg
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")

# ----------------------
# Filter Builder
# ----------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
) -> List[str]:

    filters = []

    # Validate dates with strict checking
    validated_start, validated_end, use_default = validate_date_range(start_date, end_date)
    
    if use_default:
        filters.append(f"dt = DATE '{validated_start}'")
    else:
        filters.append(f"dt BETWEEN DATE '{validated_start}' AND DATE '{validated_end}'")

    if registration_number:
        filters.append(f"registration_number = '{sanitize(registration_number)}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")

    return filters

# ===============================
# SOC DISCHARGE WITH PAGINATION
# ===============================
@router.get("/soc-discharge")
async def get_soc_discharge(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(200, le=2000),
):
    start_api = time.time()
    logger.info(f"Request /soc-discharge from {request.client.host}")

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
    validate_query_parameters(request, "soc-discharge", provided_params)

    filters = build_filters(registration_number, vendor, spv, start_date, end_date)

    cursor_filter = ""
    if cursor:
        cursor_start_time, cursor_reg = decode_cursor(cursor)
        cursor_filter = f"""
        AND (
            start_time_ist < TIMESTAMP '{cursor_start_time}'
            OR (
                start_time_ist = TIMESTAMP '{cursor_start_time}'
                AND registration_number < '{sanitize(cursor_reg)}'
            )
        )
        """

    where_clause = "WHERE " + " AND ".join(filters) if filters else ""

    query = f"""
    SELECT
        registration_number,
        dt,
        total_discharge_pct,
        first_soc,
        last_soc,
        avg_soc,
        distance_km,
        distance_source,
        energy_consumed_kwh,
        efficiency_kwh_per_km,
        soc_efficiency_pct_per_km,
        start_time_ist,
        end_time_ist,
        battery_capacity_kwh,
        vendor,
        spv,
        source
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY start_time_ist DESC, registration_number DESC
    LIMIT {limit + 1}
    """

    try:
        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]
            next_cursor = encode_cursor(str(cursor_row["start_time_ist"]), cursor_row["registration_number"])
            rows = rows[:limit]

        numeric_fields = [
            "total_discharge_pct", "first_soc", "last_soc", "avg_soc",
            "distance_km", "energy_consumed_kwh", "efficiency_kwh_per_km",
            "soc_efficiency_pct_per_km", "battery_capacity_kwh"
        ]
        datetime_fields = ["start_time_ist", "end_time_ist"]
        date_fields = ["dt"]
        rows = [convert_row_types(r, numeric_fields, datetime_fields, date_fields) for r in rows]

        duration_api = round(time.time() - start_api, 3)
        return JSONResponse({
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": duration_api}
        })

    except Exception as e:
        logger.error(f"Error in /soc-discharge: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ===============================
# VEHICLE EFFICIENCY TREND
# ===============================
@router.get("/soc-discharge/efficiency-trend")
async def efficiency_trend(
    request: Request,
    registration_number: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    start_api = time.time()
    logger.info(f"Request /efficiency-trend from {request.client.host} for {registration_number}")

    filters = [f"registration_number = '{sanitize(registration_number)}'"]
    if start_date:
        filters.append(f"dt >= DATE '{start_date}'")
    if end_date:
        filters.append(f"dt <= DATE '{end_date}'")

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        dt,
        efficiency_kwh_per_km,
        soc_efficiency_pct_per_km,
        distance_km,
        source
    FROM {TABLE}
    {where_clause}
    ORDER BY dt
    """

    try:
        results = athena.execute_query(query)
        numeric_fields = ["efficiency_kwh_per_km", "soc_efficiency_pct_per_km", "distance_km"]
        date_fields = ["dt"]
        results = [convert_row_types(r, numeric_fields, [], date_fields) for r in results]

        duration_api = round(time.time() - start_api, 3)
        return JSONResponse({"data": results, "metrics": {"execution_time_seconds": duration_api}})

    except Exception as e:
        logger.error(f"Error in /efficiency-trend: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ===============================
# FLEET EFFICIENCY
# ===============================
@router.get("/soc-discharge/fleet-efficiency")
async def fleet_efficiency(request: Request):
    start_api = time.time()
    logger.info(f"Request /fleet-efficiency from {request.client.host}")

    query = f"""
    SELECT
        vendor,
        AVG(efficiency_kwh_per_km) AS avg_efficiency,
        AVG(distance_km) AS avg_distance,
        AVG(energy_consumed_kwh) AS avg_energy
    FROM {TABLE}
    GROUP BY vendor
    """

    try:
        results = athena.execute_query(query)
        numeric_fields = ["avg_efficiency", "avg_distance", "avg_energy"]
        results = [convert_row_types(r, numeric_fields) for r in results]

        duration_api = round(time.time() - start_api, 3)
        return JSONResponse({"data": results, "metrics": {"execution_time_seconds": duration_api}})

    except Exception as e:
        logger.error(f"Error in /fleet-efficiency: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

# ===============================
# VEHICLE SUMMARY WITH PAGINATION
# ===============================
@router.get("/soc-discharge/vehicle-summary")
async def vehicle_summary(
    request: Request,
    registration_number: str,
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
):
    start_api = time.time()
    logger.info(f"Request /vehicle-summary from {request.client.host} for {registration_number}")

    filters = [f"registration_number = '{sanitize(registration_number)}'"]
    cursor_filter = ""
    if cursor:
        cursor_dt = base64.b64decode(cursor).decode()
        cursor_filter = f"AND dt < DATE '{cursor_dt}'"

    where_clause = "WHERE " + " AND ".join(filters)
    query = f"""
    SELECT
        registration_number,
        dt,
        total_discharge_pct,
        distance_km,
        energy_consumed_kwh,
        efficiency_kwh_per_km,
        soc_efficiency_pct_per_km,
        start_time_ist,
        end_time_ist,
        source,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY dt DESC
    LIMIT {limit + 1}
    """

    try:
        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False
        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]
            next_cursor = base64.b64encode(str(cursor_row["dt"]).encode()).decode()
            rows = rows[:limit]

        numeric_fields = [
            "total_discharge_pct", "distance_km", "energy_consumed_kwh",
            "efficiency_kwh_per_km", "soc_efficiency_pct_per_km"
        ]
        datetime_fields = ["start_time_ist", "end_time_ist"]
        date_fields = ["dt"]
        rows = [convert_row_types(r, numeric_fields, datetime_fields, date_fields) for r in rows]

        duration_api = round(time.time() - start_api, 3)
        return JSONResponse({
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": duration_api}
        })

    except Exception as e:
        logger.error(f"Error in /vehicle-summary: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))