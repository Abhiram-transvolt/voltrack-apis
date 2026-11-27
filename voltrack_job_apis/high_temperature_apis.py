from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import math
import re
import logging
import time
from sqlalchemy.orm import Session
from sqlalchemy import text
from fastapi import Depends
from aws_s3_service import AthenaService
from api_auth_service import get_db
from .parameter_validator import (
    validate_query_parameters,
    get_default_source,
    validate_source_regex,
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_registration_number as validate_registration,
    # Aliased: this module defines its own stricter local validate_date_range
    # (mandatory pairing, no future dates) that neither endpoint here has
    # ever actually enforced — a one-sided range is a documented, tested
    # contract (test_partial_date_range_is_allowed). Only the inverted-range
    # check applies here, so the shared, narrower helper is used under a
    # different name to avoid silently shadowing/being shadowed by the local one.
    validate_date_range as validate_date_order,
)


router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".high_temperature'

# ---------------------------------------------------------
# Timezone
# ---------------------------------------------------------
IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------
# Logger Setup
# ---------------------------------------------------------
logger = logging.getLogger("high_temperature_api")
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)


def _convert_numeric(value: Any, field: str, integer: bool = False) -> Any:
    if value in (None, ""):
        return None

    try:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError
        if integer:
            if not number.is_integer():
                raise ValueError
            return int(number)
        return number
    except (ValueError, TypeError, OverflowError):
        logger.warning("Invalid numeric value for %s; returning null", field)
        return None


# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------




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
# Cursor Utilities
# ---------------------------------------------------------
def encode_cursor(*args: str) -> str:
    raw = "|".join(args)
    return base64.b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> List[str]:
    try:
        decoded = base64.b64decode(cursor).decode()
        return decoded.split("|")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")



# ---------------------------------------------------------
# Vendor Mapping
# ---------------------------------------------------------

SPV_VENDOR_MAPPING = {
    "intangles": ["ULTRATECH", "VECV", "MBMT", "UMT"],
    "eka": ["NAGPUR", "UMT", "MBMT"],
    "propel": ["STAR_CEMENT"],
    "iplt": ["ULTRATECH"],
    "eim": ["JM_BAXI", "GTI"]
}

# Create reverse mapping from SPV to vendor (case-insensitive)
SPV_TO_VENDOR = {}
for vendor, spvs in SPV_VENDOR_MAPPING.items():
    for spv in spvs:
        SPV_TO_VENDOR[spv.upper()] = vendor

def get_valid_spv_vendor_pairs():
    pairs = []
    for vendor, spvs in SPV_VENDOR_MAPPING.items():
        for spv in spvs:
            pairs.append((spv, vendor))
    return pairs


def build_spv_vendor_filter():
    pairs = get_valid_spv_vendor_pairs()
    conditions = [f"(spv = '{spv}' AND vendor = '{vendor}')" for spv, vendor in pairs]
    return " OR ".join(conditions)


# ---------------------------------------------------------
# Source Default Mapping
# ---------------------------------------------------------



    # Only SPV provided

# ==========================================================
# COMMON DEPOT FETCH FUNCTION
# ==========================================================
def get_depot_mapping(db: Session, registration_numbers: List[str]) -> Dict[str, str]:
    if not registration_numbers:
        return {}

    query = text("""
        SELECT registration_number, depot
        FROM dashboard_vehicle
        WHERE registration_number = ANY(:regs)
    """)

    result = db.execute(query, {"regs": registration_numbers})
    rows = result.mappings().all()

    return {
        row["registration_number"]: row["depot"]
        for row in rows
    }

# ---------------------------------------------------------
# Filter Builder
# ---------------------------------------------------------
def build_filters(
    registration_number: Optional[str] = None,
    vendor: Optional[str] = None,
    spv: Optional[str] = None,
    status: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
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
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")
    if status:
        filters.append(f"status = '{status}'")

    return filters


# ---------------------------------------------------------
# Row Conversion
# ---------------------------------------------------------
def convert_row_types(row: Dict[str, Any], numeric_fields: List[str] = None) -> Dict[str, Any]:
    numeric_fields = numeric_fields or []
    converted = {}
    for k, v in row.items():
        if k in numeric_fields and v is not None:
            converted[k] = float(v)
        else:
            converted[k] = v
    return converted


# ==========================================================
# HIGH TEMPERATURE RECORDS WITH PAGINATION
# ==========================================================
@router.get("/high-temperature")
async def get_high_temperature(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
    db: Session = Depends(get_db)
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
                "source": source,
                "status": status,
                "start_date": start_date,
                "end_date": end_date,
                "cursor": cursor,
                "limit": limit,
            }.items() if v is not None
        }
        validate_query_parameters(request, "high-temperature", provided_params)
        validate_date_order(start_date, end_date)

        filters = build_filters(registration_number, vendor, spv, status, start_date, end_date)

        # Apply default source based on vendor if not explicitly provided
        effective_source = source or get_default_source(vendor, spv)
        if effective_source:
            effective_source = validate_source_regex(effective_source)
            filters.append(f"source = '{effective_source}'")

        cursor_filter = ""
        if cursor:
            cursor_time, cursor_reg = decode_cursor(cursor)
            cursor_filter = f"""
            AND (
                max_temp_time < TIMESTAMP '{cursor_time}'
                OR (max_temp_time = TIMESTAMP '{cursor_time}' AND registration_number < '{cursor_reg}')
            )
            """

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        query = f"""
        SELECT *
        FROM {TABLE}
        {where_clause}
        {cursor_filter}
        ORDER BY max_temp_time DESC, registration_number DESC
        LIMIT {limit + 1}
        """

        rows = athena.execute_query(query)

        numeric_fields = [
            "max_temperature", "min_temperature",
            "max_temp_pack_a", "max_temp_pack_b", "max_temp_pack_c",
            "min_temp_pack_a", "min_temp_pack_b", "min_temp_pack_c",
            "high_temp_duration",
            "high_temp_longest_session_min"
        ]

        for row in rows:
            for field in numeric_fields:
                if field in row:
                    row[field] = _convert_numeric(row[field], field)
            if "high_temp_readings_count" in row:
                row["high_temp_readings_count"] = _convert_numeric(
                    row["high_temp_readings_count"],
                    "high_temp_readings_count",
                    integer=True,
                )

        regs = list({r["registration_number"] for r in rows})
        depot_map = get_depot_mapping(db, regs)

        for r in rows:
            r["depot"] = depot_map.get(r["registration_number"])

        # pagination
        next_cursor = None
        has_next = False
        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit - 1]
            next_cursor = encode_cursor(str(cursor_row.get("max_temp_time", "")),
                                        cursor_row.get("registration_number", ""))
            rows = rows[:limit]

        return JSONResponse(content={
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": round(time.time() - start_time_api, 3)}
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


# ==========================================================
# VEHICLE TEMPERATURE TREND
# ==========================================================
@router.get("/high-temperature/trend")
async def vehicle_temperature_trend(
    request: Request,
    registration_number: str,
    vendor: Optional[str] = None,
    spv: Optional[str] = None,
    source: Optional[str] = Query(None),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        registration_number = validate_registration(registration_number)
        filters = [f"registration_number = '{registration_number}'"]
        if vendor:
            vendor = validate_vendor(vendor)
            filters.append(f"vendor = '{vendor}'")
        if spv:
            spv = validate_spv(spv)
            filters.append(f"spv = '{spv}'")
        # Apply default source based on vendor if not explicitly provided
        effective_source = source or get_default_source(vendor, spv)
        if effective_source:
            effective_source = validate_source_regex(effective_source)
            filters.append(f"source = '{effective_source}'")
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")
        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")
        if not start_date and not end_date:
            filters.append(f"dt = DATE '{yesterday_ist()}'")

        where_clause = "WHERE " + " AND ".join(filters)
        query = f"SELECT dt, max_temperature, source FROM {TABLE} {where_clause} ORDER BY dt"

        logger.debug(f"{client_host} - Executing trend query with filters: {filters}")
        results = athena.execute_query(query)
        results = [convert_row_types(r, numeric_fields=["max_temperature"]) for r in results]

        duration_api = time.time() - start_time_api
        return JSONResponse(content={"data": results, "metrics": {"execution_time_seconds": round(duration_api, 3)}})

    except HTTPException as e:
        logger.warning(f"{client_host} - HTTP error: {e.detail}")
        raise e
    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")

# ==========================================================
# TOP TEMPERATURE EVENTS WITH CURSOR PAGINATION
# ==========================================================
@router.get("/high-temperature/severe-events")
async def top_temperature_events(
    request: Request,
    limit: int = Query(200, le=2000),
    spv: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    cursor: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        filters = ["max_temperature >= 40"]

        if not start_date and not end_date:
            filters.append(f"dt = DATE '{yesterday_ist()}'")
        else:
            if start_date:
                filters.append(f"dt >= DATE '{start_date}'")
            if end_date:
                filters.append(f"dt <= DATE '{end_date}'")

        if spv:
            spv = validate_spv(spv)
            filters.append(f"spv = '{spv}'")

        if source:
            source = validate_source_regex(source)
            filters.append(f"source = '{source}'")

        # ==========================================================
        # CURSOR FILTER
        # ==========================================================
        cursor_filter = ""
        if cursor:
            cursor_temp_str, cursor_reg = decode_cursor(cursor)
            cursor_temp = float(cursor_temp_str)

            cursor_filter = f"""
            AND (
                max_temperature < {cursor_temp}
                OR (max_temperature = {cursor_temp} AND registration_number < '{cursor_reg}')
            )
            """

        where_clause = "WHERE " + " AND ".join(filters)

        query = f"""
        SELECT registration_number, dt, max_temperature, source
        FROM {TABLE}
        {where_clause}
        {cursor_filter}
        ORDER BY max_temperature DESC, registration_number DESC
        LIMIT {limit + 1}
        """

        logger.debug(f"{client_host} - Executing severe events query with filters: {filters}")

        rows = athena.execute_query(query)
        rows = [convert_row_types(r, numeric_fields=["max_temperature"]) for r in rows]

        # ==========================================================
        # FETCH DEPOT FROM DB
        # ==========================================================

        regs = list({r["registration_number"] for r in rows})
        depot_map = get_depot_mapping(db, regs)

        for r in rows:
            r["depot"] = depot_map.get(r["registration_number"])

        # ==========================================================
        # PAGINATION
        # ==========================================================
        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit - 1]

            next_cursor = encode_cursor(
                str(cursor_row.get("max_temperature", "")),
                cursor_row.get("registration_number", "")
            )

            rows = rows[:limit]

        duration_api = time.time() - start_time_api

        return JSONResponse(content={
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next
            },
            "metrics": {
                "execution_time_seconds": round(duration_api, 3)
            }
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")

# ==========================================================
# HIGH-TEMPERATURE SUMMARY PER SPV
# ==========================================================
@router.get("/high-temperature/count-per-spv")
async def high_temp_summary_per_spv(
    request: Request,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    source: Optional[str] = Query(None)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        if not start_date and not end_date:
            start_date = end_date = yesterday_ist()

        filters = [
            f"dt >= DATE '{start_date}'",
            f"dt <= DATE '{end_date}'"
        ]
        
        # Apply source filter if provided
        if source:
            source = validate_source_regex(source)
            filters.append(f"source = '{source}'")

        spv_vendor_filter = build_spv_vendor_filter()
        filters.append(f"({spv_vendor_filter})")

        where_clause = "WHERE " + " AND ".join(filters)

        query = f"""
        SELECT spv, SUM(high_temp_count) AS total_high_temp_events
        FROM (
            SELECT spv, registration_number,
                COUNT(CASE
                        WHEN max_temperature >= 40
                          OR max_temp_pack_a >= 40
                          OR max_temp_pack_b >= 40
                          OR max_temp_pack_c >= 40
                    THEN 1 END) AS high_temp_count
            FROM {TABLE}
            {where_clause}
            GROUP BY spv, registration_number
        ) AS vehicle_counts
        GROUP BY spv
        HAVING SUM(high_temp_count) > 0
        ORDER BY total_high_temp_events DESC, spv ASC
        """

        logger.debug(f"{client_host} - Executing FIXED high temp summary with vendor mapping")

        rows = athena.execute_query(query)
        summary = {row["spv"]: int(row["total_high_temp_events"]) for row in rows}

        return JSONResponse(content={
            "date_range": {
                "start_date": str(start_date),
                "end_date": str(end_date)
            },
            "spv_summary": summary,
            "metrics": {
                "execution_time_seconds": round(time.time() - start_time_api, 3)
            }
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


# ==========================================================
# VEHICLE-LEVEL HIGH-TEMPERATURE EVENTS PER SPV
# ==========================================================
@router.get("/high-temperature/vehicles-per-spv")
async def vehicles_high_temp_count_per_spv(
    request: Request,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    source: Optional[str] = Query(None),
    limit: Optional[int] = Query(1000),
    cursor: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        if not start_date and not end_date:
            start_date = end_date = yesterday_ist()

        # ==========================================================
        # FILTERS
        # ==========================================================
        filters = [
            f"dt >= DATE '{start_date}'",
            f"dt <= DATE '{end_date}'",
            f"({build_spv_vendor_filter()})"
        ]
        
        # Apply source filter if provided
        if source:
            source = validate_source_regex(source)
            filters.append(f"source = '{source}'")

        where_clause = "WHERE " + " AND ".join(filters)

        # ==========================================================
        # CURSOR FIX (NO vendor anymore)
        # ==========================================================
        cursor_filter = ""
        if cursor:
            try:
                last_spv, last_reg = base64.b64decode(cursor).decode().split("|")
                cursor_filter = (
                    f"AND (spv > '{last_spv}' OR "
                    f"(spv = '{last_spv}' AND registration_number > '{last_reg}'))"
                )
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid cursor")

        # ==========================================================
        # FIXED QUERY (NO vendor grouping)
        # ==========================================================
        query = f"""
        SELECT spv, registration_number,
            COUNT(CASE
                    WHEN max_temperature >= 40
                      OR max_temp_pack_a >= 40
                      OR max_temp_pack_b >= 40
                      OR max_temp_pack_c >= 40
                THEN 1 END) AS high_temp_event_count
        FROM {TABLE}
        {where_clause}
        {cursor_filter}
        GROUP BY spv, registration_number
        HAVING COUNT(CASE
                        WHEN max_temperature >= 40
                          OR max_temp_pack_a >= 40
                          OR max_temp_pack_b >= 40
                          OR max_temp_pack_c >= 40
                    THEN 1 END) > 0
        ORDER BY spv ASC, high_temp_event_count DESC, registration_number ASC
        """

        if limit:
            query += f" LIMIT {limit + 1}"

        logger.debug(f"{client_host} - Executing FIXED vehicle-level high temp query")

        rows = athena.execute_query(query)

        # ==========================================================
        # PAGINATION (UPDATED CURSOR)
        # ==========================================================
        next_cursor = None
        if limit and len(rows) > limit:
            last_row = rows[limit - 1]
            next_cursor = base64.b64encode(
                f"{last_row['spv']}|{last_row['registration_number']}".encode()
            ).decode()
            rows = rows[:limit]

        # ==========================================================
        # RESPONSE BUILD
        # ==========================================================
        spv_dict = {}
        spv_totals = {}

        for row in rows:
            spv_name = row["spv"]
            reg = row["registration_number"]
            count = int(row["high_temp_event_count"])

            spv_totals[spv_name] = spv_totals.get(spv_name, 0) + count

            spv_dict.setdefault(spv_name, []).append({
                "registration_number": reg,
                "high_temp_event_count": count,
            })

        duration_api = time.time() - start_time_api

        return JSONResponse(content={
            "date_range": {
                "start_date": str(start_date),
                "end_date": str(end_date)
            },
            "spv_totals": spv_totals,
            "data": spv_dict,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": next_cursor is not None
            },
            "metrics": {
                "execution_time_seconds": round(duration_api, 3)
            }
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


def empty_string_to_none(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        k: (None if isinstance(v, str) and v.strip() == "" else v)
        for k, v in row.items()
    }

@router.get("/high-temperature/min-max")
async def get_min_max_temperature(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
    db: Session = Depends(get_db)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        validate_date_order(start_date, end_date)

        # ---------------------------------------------------------
        # FILTERS
        # ---------------------------------------------------------
        filters = build_filters(
            registration_number=registration_number,
            vendor=vendor,
            spv=spv,
            start_date=start_date,
            end_date=end_date
        )

        # Apply default source based on vendor if not explicitly provided
        effective_source = source or get_default_source(vendor, spv)
        if effective_source:
            filters.append(f"source = '{effective_source}'")

        # ---------------------------------------------------------
        # CURSOR FILTER
        # ---------------------------------------------------------
        cursor_filter = ""
        if cursor:
            cursor_time, cursor_reg = decode_cursor(cursor)
            cursor_filter = f"""
            AND (
                max_temp_time < TIMESTAMP '{cursor_time}'
                OR (max_temp_time = TIMESTAMP '{cursor_time}' AND registration_number < '{cursor_reg}')
            )
            """

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        # ---------------------------------------------------------
        # QUERY (ONLY REQUIRED FIELDS)
        # ---------------------------------------------------------
        query = f"""
        SELECT 
            registration_number,
            max_temperature,
            min_temperature,
            max_temp_time,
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

        rows = athena.execute_query(query)

        # ---------------------------------------------------------
        # TYPE CONVERSION
        # ---------------------------------------------------------
        rows = [
            empty_string_to_none(
                convert_row_types(
                    r,
                    numeric_fields=["max_temperature", "min_temperature"]
                )
            )
            for r in rows
        ]

        # ---------------------------------------------------------
        # DEPOT MAPPING
        # ---------------------------------------------------------
        regs = list({r["registration_number"] for r in rows})
        depot_map = get_depot_mapping(db, regs)

        for r in rows:
            depot_val = depot_map.get(r["registration_number"])
            r["depot"] = depot_val if depot_val else None

        # ---------------------------------------------------------
        # PAGINATION
        # ---------------------------------------------------------
        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit - 1]

            next_cursor = encode_cursor(
                str(cursor_row.get("max_temp_time", "")),
                cursor_row.get("registration_number", "")
            )

            rows = rows[:limit]

        # ---------------------------------------------------------
        # RESPONSE
        # ---------------------------------------------------------
        return JSONResponse(content={
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next
            },
            "metrics": {
                "execution_time_seconds": round(time.time() - start_time_api, 3)
            }
        })

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")





