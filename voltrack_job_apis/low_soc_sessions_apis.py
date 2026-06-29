from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64
import re
import time
import logging
from sqlalchemy.orm import Session
from sqlalchemy import text
from fastapi import Depends
from api_auth_service import get_db
from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters

router = APIRouter()
athena = AthenaService()
TABLE = '"voltrack_jobs".low_soc_sessions'
IST = timezone(timedelta(hours=5, minutes=30))
REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")
logger = logging.getLogger("low_soc_api")


# ---------------------------------------------------------
# Vendor Mapping
# ---------------------------------------------------------
SPV_VENDOR_MAPPING = {
    "intangles": ["ULTRATECH", "UMT", "MBMT", "VECV"],
    "eka": ["NAGPUR"],
    "propel": ["STAR_CEMENT"]
}

# Create reverse mapping from SPV to vendor (case-insensitive)
SPV_TO_VENDOR = {}
for vendor, spvs in SPV_VENDOR_MAPPING.items():
    for spv in spvs:
        SPV_TO_VENDOR[spv.lower()] = vendor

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

def build_strict_date_filter(start_date, end_date):
    today_ist = datetime.now(IST).date()
    
    # Case 1: No dates → default yesterday
    if not start_date and not end_date:
        y = yesterday_ist()
        return f"dt = DATE '{y}'", y, y, True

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
    return (
        f"dt BETWEEN DATE '{start_date}' AND DATE '{end_date}'",
        start_date,
        end_date,
        False
    )
# ---------------------------------------------------------
# Depot Mapping
# ---------------------------------------------------------
def get_depot_mapping(db: Session, registration_numbers):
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
# Validation Utilities
# ---------------------------------------------------------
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


# ---------------------------------------------------------
# Cursor Encoding / Decoding
# ---------------------------------------------------------
def encode_cursor(value1: str, value2: str) -> str:
    return base64.b64encode(f"{value1}|{value2}".encode()).decode()


def decode_cursor(cursor: str):
    try:
        v1, v2 = base64.b64decode(cursor).decode().split("|")
        return v1, v2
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

    return filters


# ---------------------------------------------------------
# Row Conversion Utility
# ---------------------------------------------------------
def convert_row_types(row: dict, numeric_fields: List[str]):
    """Convert only numeric fields to int/float; leave strings (timestamps, durations) untouched."""
    converted = {}
    for k, v in row.items():
        if k in numeric_fields:
            try:
                converted[k] = float(v) if "." in str(v) else int(v)
            except Exception:
                converted[k] = v
        else:
            converted[k] = v
    return converted


# ==========================================================
# DISCHARGE SESSIONS WITH PAGINATION
# ==========================================================
@router.get("/low-soc-sessions")
async def get_discharge_sessions(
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
        validate_query_parameters(request, "low-soc-sessions", provided_params)
        
        filters = build_filters(registration_number, vendor, spv, start_date, end_date)

        # Apply default source based on vendor if not explicitly provided
        effective_source = source or get_default_source(vendor, spv)
        if effective_source:
            filters.append(f"source = '{effective_source}'")

        cursor_filter = ""
        if cursor:
            cursor_time, cursor_reg = decode_cursor(cursor)
            cursor_filter = f"""
            AND (
                start_time < TIMESTAMP '{cursor_time}'
                OR (start_time = TIMESTAMP '{cursor_time}' AND registration_number < '{cursor_reg}')
            )
            """

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        query = f"""
        SELECT
            registration_number,
            start_time,
            end_time,
            lowest_soc_time,
            start_soc,
            min_soc,
            duration,
            readings_count,
            charging_status,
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

        logger.info(f"{client_host} - Executing low-SOC query with filters: {filters}")

        rows = athena.execute_query(query)

        numeric_fields = ["start_soc", "min_soc", "readings_count", "charging_status"]
        rows = [convert_row_types(r, numeric_fields) for r in rows]

        # ==========================================================
        # DEPOT MAPPING (ADDED)
        # ==========================================================
        regs = list({r["registration_number"] for r in rows})
        depot_map = get_depot_mapping(db, regs)

        for r in rows:
            depot_val = depot_map.get(r["registration_number"])
            r["depot"] = None if depot_val == "" else depot_val

        # ==========================================================
        # PAGINATION
        # ==========================================================
        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]

            next_cursor = encode_cursor(
                str(cursor_row["start_time"]),
                cursor_row["registration_number"]
            )

            rows = rows[:limit]

        duration_api = time.time() - start_time_api

        logger.info(f"{client_host} - Retrieved {len(rows)} rows in {duration_api:.3f}s")

        return JSONResponse({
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

    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")

# ==========================================================
# FLEET SUMMARY
# ==========================================================
@router.get("/low-soc-sessions/fleet-summary")
async def fleet_summary(
    request: Request,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    source: Optional[str] = Query(None),
    top_n: int = Query(3, ge=1, le=20),
    db: Session = Depends(get_db)   # ✅ ADD THIS
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        # ✅ DATE FILTER
        date_filter, final_start, final_end, default_applied = \
            build_strict_date_filter(start_date, end_date)

        # ✅ SOURCE FILTER - Apply defaults for each vendor if source not explicitly provided
        source_filters = []
        if source:
            # Explicit source provided
            source_filters.append(f"source = '{source}'")
        else:
            # Build default sources for each vendor in the mapping
            source_conditions = []
            for vendor, default_src in SOURCE_DEFAULTS.items():
                spvs = SPV_VENDOR_MAPPING.get(vendor, [])
                spv_list = ", ".join(f"'{spv}'" for spv in spvs)
                if spv_list:
                    source_conditions.append(f"(spv IN ({spv_list}) AND source = '{default_src}')")
            if source_conditions:
                source_filters.append("(" + " OR ".join(source_conditions) + ")")

        where_clause = f"""
        WHERE
            {date_filter}
            AND ({build_spv_vendor_filter()})
        """
        if source_filters:
            where_clause += "AND " + " AND ".join(source_filters)

        query = f"""
        WITH vehicle_sessions AS (
            SELECT
                spv,
                vendor,
                registration_number,
                COUNT(*) AS session_count,
                MIN(min_soc) AS worst_soc
            FROM {TABLE}
            {where_clause}
            GROUP BY spv, vendor, registration_number
        ),

        spv_summary AS (
            SELECT
                spv,
                vendor,
                SUM(session_count) AS total_sessions,
                COUNT(DISTINCT registration_number) AS vehicle_count
            FROM vehicle_sessions
            GROUP BY spv, vendor
        ),

        ranked_vehicles AS (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY spv, vendor
                    ORDER BY worst_soc ASC
                ) AS rank
            FROM vehicle_sessions
        )

        SELECT
            s.spv,
            s.vendor,
            s.total_sessions,
            s.vehicle_count,

            r.registration_number,
            r.worst_soc,
            r.session_count AS vehicle_sessions

        FROM spv_summary s
        LEFT JOIN ranked_vehicles r
            ON s.spv = r.spv AND s.vendor = r.vendor
        WHERE r.rank <= {top_n}
        ORDER BY s.total_sessions DESC, r.rank ASC
        """

        rows = athena.execute_query(query)

        # ✅ FETCH DEPOTS
        regs = list({r["registration_number"] for r in rows if r["registration_number"]})
        depot_map = get_depot_mapping(db, regs)

        # ✅ STRUCTURE RESPONSE
        result = {}

        for r in rows:
            key = f"{r['spv']}|{r['vendor']}"

            if key not in result:
                result[key] = {
                    "spv": r["spv"],
                    "vendor": r["vendor"],
                    "total_low_soc_sessions": int(r["total_sessions"]),
                    "vehicle_count": int(r["vehicle_count"]),
                    "worst_vehicles": []
                }

            # ✅ DEPOT CLEANING
            depot_val = depot_map.get(r["registration_number"])
            if isinstance(depot_val, str):
                depot_val = depot_val.strip()
            depot_val = depot_val if depot_val else None

            result[key]["worst_vehicles"].append({
                "registration_number": r["registration_number"],
                "worst_soc": float(r["worst_soc"]),
                "low_soc_session_count": int(r["vehicle_sessions"]),
                "depot": depot_val   # ✅ ADDED
            })

        duration_api = round(time.time() - start_time_api, 3)

        return JSONResponse({
            "date_range": {
                "start_date": str(final_start),
                "end_date": str(final_end),
                "default_applied": default_applied
            },
            "top_n": top_n,
            "data": list(result.values()),
            "metrics": {
                "execution_time_seconds": duration_api
            }
        })

    except HTTPException as e:
        logger.warning(f"{client_host} - Client error: {e.detail}")
        raise e

    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


# ==========================================================
# VEHICLE HISTORY
# ==========================================================
@router.get("/low-soc-sessions/vehicle-history")
async def vehicle_history(
    request: Request,
    registration_number: str,
    source: Optional[str] = Query(None),
    cursor: Optional[str] = None,
    limit: int = Query(200, le=2000)
):
    start_time_api = time.time()
    client_host = request.client.host

    registration_number = validate_registration(registration_number)
    filters = [f"registration_number = '{registration_number}'"]
    if source:
        filters.append(f"source = '{source}'")
    cursor_filter = ""
    if cursor:
        cursor_time, _ = decode_cursor(cursor)
        cursor_filter = f"AND start_time < TIMESTAMP '{cursor_time}'"
    where_clause = "WHERE " + " AND ".join(filters)
    query = f"""
    SELECT
        registration_number,
        start_time,
        end_time,
        start_soc,
        min_soc,
        duration,
        readings_count,
        vendor,
        spv,
        source
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY start_time DESC
    LIMIT {limit + 1}
    """
    try:
        rows = athena.execute_query(query)
        numeric_fields = ["start_soc", "min_soc", "readings_count"]
        rows = [convert_row_types(r, numeric_fields) for r in rows]

        next_cursor = None
        has_next = False
        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]
            next_cursor = encode_cursor(str(cursor_row["start_time"]), cursor_row["registration_number"])
            rows = rows[:limit]

        duration_api = time.time() - start_time_api
        return JSONResponse({
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": round(duration_api, 3)}
        })
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ==========================================================
# SUMMARY PER SPV (DISTINCT VEHICLES)
# ==========================================================
@router.get("/low-soc-sessions/count-per-spv")
async def low_soc_summary_per_spv(
    request: Request,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    source: Optional[str] = Query(None)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        date_filter, final_start, final_end, default_applied = \
            build_strict_date_filter(start_date, end_date)

        # ✅ SOURCE FILTER - Apply defaults for each vendor if source not explicitly provided
        source_filters = []
        if source:
            # Explicit source provided
            source_filters.append(f"source = '{source}'")
        else:
            # Build default sources for each vendor in the mapping
            source_conditions = []
            for vendor, default_src in SOURCE_DEFAULTS.items():
                spvs = SPV_VENDOR_MAPPING.get(vendor, [])
                spv_list = ", ".join(f"'{spv}'" for spv in spvs)
                if spv_list:
                    source_conditions.append(f"(spv IN ({spv_list}) AND source = '{default_src}')")
            if source_conditions:
                source_filters.append("(" + " OR ".join(source_conditions) + ")")

        filters = [
            date_filter,
            f"({build_spv_vendor_filter()})"
        ]
        if source_filters:
            filters.extend(source_filters)

        where_clause = "WHERE " + " AND ".join(filters)

        query = f"""
        WITH valid_data AS (
            SELECT DISTINCT
                spv,
                vendor,
                registration_number
            FROM {TABLE}
            {where_clause}
        )

        SELECT
            spv,
            COUNT(DISTINCT registration_number) AS vehicle_count
        FROM valid_data
        GROUP BY spv
        HAVING COUNT(DISTINCT registration_number) > 0
        ORDER BY vehicle_count DESC, spv ASC
        """

        rows = athena.execute_query(query)

        summary = {
            row["spv"]: int(row["vehicle_count"])
            for row in rows
        }

        return JSONResponse({
            "date_range": {
                "start_date": str(final_start),
                "end_date": str(final_end),
                "default_applied": default_applied
            },
            "spv_summary": summary,
            "metrics": {
                "execution_time_seconds": round(time.time() - start_time_api, 3)
            }
        })

    except HTTPException as e:
        raise e

    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


# ==========================================================
# VEHICLES PER SPV (DISTINCT + WORST SOC)
# ==========================================================
@router.get("/low-soc-sessions/vehicles-per-spv")
async def low_soc_vehicles_per_spv(
    request: Request,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    source: Optional[str] = Query(None),
    limit: Optional[int] = Query(1000, le=5000),
    cursor: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        date_filter, final_start, final_end, default_applied = \
            build_strict_date_filter(start_date, end_date)

        # ✅ SOURCE FILTER - Apply defaults for each vendor if source not explicitly provided
        source_filters = []
        if source:
            # Explicit source provided
            source_filters.append(f"source = '{source}'")
        else:
            # Build default sources for each vendor in the mapping
            source_conditions = []
            for vendor, default_src in SOURCE_DEFAULTS.items():
                spvs = SPV_VENDOR_MAPPING.get(vendor, [])
                spv_list = ", ".join(f"'{spv}'" for spv in spvs)
                if spv_list:
                    source_conditions.append(f"(spv IN ({spv_list}) AND source = '{default_src}')")
            if source_conditions:
                source_filters.append("(" + " OR ".join(source_conditions) + ")")

        filters = [
            date_filter,
            f"({build_spv_vendor_filter()})"
        ]
        if source_filters:
            filters.extend(source_filters)

        where_clause = "WHERE " + " AND ".join(filters)

        cursor_filter = ""
        if cursor:
            try:
                last_spv, last_reg = base64.b64decode(cursor).decode().split("|")
                cursor_filter = f"""
                AND (
                    spv > '{last_spv}'
                    OR (spv = '{last_spv}' AND registration_number > '{last_reg}')
                )
                """
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid cursor")

        query = f"""
        WITH vehicle_sessions AS (
            SELECT
                spv,
                vendor,
                registration_number,
                COUNT(*) AS session_count
            FROM {TABLE}
            {where_clause}
            GROUP BY spv, vendor, registration_number
        )

        SELECT *
        FROM vehicle_sessions
        WHERE session_count > 0
        {cursor_filter}
        ORDER BY spv ASC, registration_number ASC
        """

        if limit:
            query += f" LIMIT {limit + 1}"

        rows = athena.execute_query(query)

        regs = list({r["registration_number"] for r in rows})
        depot_map = get_depot_mapping(db, regs)

        next_cursor = None
        if limit and len(rows) > limit:
            last_row = rows[limit]
            next_cursor = base64.b64encode(
                f"{last_row['spv']}|{last_row['registration_number']}".encode()
            ).decode()
            rows = rows[:limit]

        spv_dict = {}
        spv_totals = {}

        for row in rows:
            spv = row["spv"]
            reg = row["registration_number"]

            depot_val = depot_map.get(reg)
            if isinstance(depot_val, str):
                depot_val = depot_val.strip()
            depot_val = depot_val if depot_val else None

            entry = {
                "registration_number": reg,
                "vendor": row["vendor"],
                "low_soc_session_count": int(row["session_count"]),
                "depot": depot_val
            }

            spv_dict.setdefault(spv, []).append(entry)
            spv_totals[spv] = spv_totals.get(spv, 0) + entry["low_soc_session_count"]

        duration_api = round(time.time() - start_time_api, 3)

        return JSONResponse({
            "date_range": {
                "start_date": str(final_start),
                "end_date": str(final_end),
                "default_applied": default_applied
            },
            "spv_totals": spv_totals,
            "data": spv_dict,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": next_cursor is not None
            },
            "metrics": {
                "execution_time_seconds": duration_api
            }
        })

    except HTTPException as e:
        logger.warning(f"{client_host} - Client error: {e.detail}")
        raise e

    except Exception as e:
        logger.error(f"{client_host} - Error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


