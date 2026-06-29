from fastapi import APIRouter, Query, HTTPException, Request, Depends
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import logging
import time
import json
from sqlalchemy.orm import Session
from sqlalchemy import text
from api_auth_service import get_db
from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters, build_parameter_help

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".daily_soh'

# ---------------------------------------------------------
# Timezone
# ---------------------------------------------------------

IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------
# Logger Setup
# ---------------------------------------------------------

logger = logging.getLogger("daily_soh_api")
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)

# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------

REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")

SPV_VENDOR_MAPPING = {
    "intangles": ["ULTRATECH", "UMT", "MBMT", "VECV"],
    "eka": ["NAGPUR"],
    "propel": ["STAR_CEMENT"]
}

# Create reverse mapping from SPV to vendor for case-insensitive lookups
SPV_TO_VENDOR = {}
for vendor, spvs in SPV_VENDOR_MAPPING.items():
    for spv in spvs:
        SPV_TO_VENDOR[spv.upper()] = vendor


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
        spv_normalized = spv.upper()
        if spv_normalized in SPV_TO_VENDOR:
            vendor_from_spv = SPV_TO_VENDOR[spv_normalized]
            return SOURCE_DEFAULTS.get(vendor_from_spv)

    # If vendor is specified, use vendor's default source
    if vendor:
        vendor_normalized = vendor.lower()
        return SOURCE_DEFAULTS.get(vendor_normalized)

    return None


# ---------------------------------------------------------
# CLEAN FUNCTION
# ---------------------------------------------------------

def clean(value):
    if isinstance(value, str) and value.strip() == "":
        return None
    return value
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
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")

    return filters


# ---------------------------------------------------------
# Data Type Conversion
# ---------------------------------------------------------

def convert_row_types(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert Athena string rows to proper types.
    """
    return {
        "registration_number": row.get("registration_number"),
        "soh": float(row["soh"]) if row.get("soh") else None,
        "odometer": float(row["odometer"]) if row.get("odometer") else None,
        "health_status": row.get("health_status"),
        "source": row.get("source"),
        "dt": row.get("dt"),
        "vendor": row.get("vendor"),
        "spv": row.get("spv"),
    }


# ==========================================================
# DAILY SOH DATA WITH CURSOR PAGINATION
# ==========================================================

@router.get("/daily-soh")
async def get_daily_soh(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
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
                "source": source,
                "start_date": start_date,
                "end_date": end_date,
                "cursor": cursor,
                "limit": limit,
            }.items() if v is not None
        }
        validate_query_parameters(request, "daily-soh", provided_params)
        
        filters = build_filters(registration_number, vendor, spv, start_date, end_date)
        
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
                OR (dt = DATE '{cursor_dt}' AND registration_number < '{cursor_reg}')
            )
            """

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        query = f"""
        SELECT
            registration_number,
            soh,
            odometer,
            health_status,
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

        next_cursor = None
        has_next = False
        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]
            next_cursor = encode_cursor(cursor_row["dt"], cursor_row["registration_number"])
            rows = rows[:limit]

        duration_api = time.time() - start_time_api
        logger.info(f"{client_host} - Retrieved {len(rows)} rows in {duration_api:.3f}s")

        return JSONResponse(
            content={
                "data": rows,
                "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
                "metrics": {"execution_time_seconds": round(duration_api, 3)}
            }
        )

    except HTTPException as e:
        logger.warning(f"{client_host} - HTTP error: {e.detail}")
        raise e
    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


# ==========================================================
# VEHICLE SOH TREND
# ==========================================================

@router.get("/daily-soh/trend")
async def soh_trend(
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
            filters.append(f"vendor = '{vendor}'")
        if spv:
            filters.append(f"spv = '{spv}'")
        # Apply default source based on vendor if not explicitly provided
        effective_source = source or get_default_source(vendor,spv)
        if effective_source:
            filters.append(f"source = '{effective_source}'")
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")
        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")
        if not start_date and not end_date:
            filters.append(f"dt = DATE '{yesterday_ist()}'")

        where_clause = "WHERE " + " AND ".join(filters)
        query = f"""
        SELECT
            dt,
            soh,
            odometer,
            source
        FROM {TABLE}
        {where_clause}
        ORDER BY dt
        """

        logger.info(f"{client_host} - Executing Athena query for trend with filters: {filters}")
        results = athena.execute_query(query)
        results = [
            {
                "dt": r["dt"],
                "soh": float(r["soh"]) if r.get("soh") else None,
                "odometer": float(r["odometer"]) if r.get("odometer") else None,
                "source": r.get("source")
            }
            for r in results
        ]

        duration_api = time.time() - start_time_api
        logger.info(f"{client_host} - Trend query returned {len(results)} rows in {duration_api:.3f}s")

        return JSONResponse(
            content={"data": results, "metrics": {"execution_time_seconds": round(duration_api, 3)}}
        )

    except HTTPException as e:
        logger.warning(f"{client_host} - HTTP error: {e.detail}")
        raise e
    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


# ==========================================================
# FLEET HEALTH DISTRIBUTION
# ==========================================================

@router.get("/daily-soh/fleet-health")
async def fleet_health(
    request: Request,
    vendor: Optional[str] = None,
    spv: Optional[str] = None,
    source: Optional[str] = Query(None),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        filters = []
        if not start_date and not end_date:
            filters.append(f"dt = DATE '{yesterday_ist()}'")
        else:
            if start_date:
                filters.append(f"dt >= DATE '{start_date}'")
            if end_date:
                filters.append(f"dt <= DATE '{end_date}'")
        if vendor:
            filters.append(f"vendor = '{vendor}'")
        if spv:
            filters.append(f"spv = '{spv}'")
        # Apply default source based on vendor if not explicitly provided
        effective_source = source or get_default_source(vendor, spv)
        if effective_source:
            filters.append(f"source = '{effective_source}'")

        where_clause = "WHERE " + " AND ".join(filters) if filters else ""

        query = f"""
        SELECT
            health_status,
            COUNT(*) AS vehicles,
            source
        FROM {TABLE}
        {where_clause}
        GROUP BY health_status, source
        """

        logger.info(f"{client_host} - Executing fleet health query with filters: {filters}")
        results = athena.execute_query(query)
        results = [
            {"health_status": r["health_status"], "vehicles": int(r["vehicles"]), "source": r.get("source")}
            for r in results
        ]

        duration_api = time.time() - start_time_api
        logger.info(f"{client_host} - Fleet health returned {len(results)} rows in {duration_api:.3f}s")

        return JSONResponse(
            content={"data": results, "metrics": {"execution_time_seconds": round(duration_api, 3)}}
        )

    except HTTPException as e:
        logger.warning(f"{client_host} - HTTP error: {e.detail}")
        raise e
    except Exception as e:
        logger.error(f"{client_host} - Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")

# ==========================================================
# SPV TO VENDOR MAPPING
# ==========================================================
# ==========================================================
# CONFIG
# ==========================================================

DEFAULT_LIMIT = 200
MAX_LIMIT = 2000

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




# ==========================================================
# HELPER FUNCTION
# ==========================================================

def get_vendor_from_spv(spv_name):

    if not spv_name:
        return None

    spv_upper = spv_name.strip().upper()

    for vendor_name, spv_list in SPV_VENDOR_MAPPING.items():

        if spv_upper in spv_list:
            return vendor_name

    return None

# ==========================================================
# CURSOR HELPERS
# ==========================================================

def encode_all_soh_cursor(updated_date, registration_number):

    payload = {
        "updated_date": str(updated_date),
        "registration_number": registration_number
    }

    encoded = base64.b64encode(
        json.dumps(payload).encode()
    ).decode()

    return encoded


def decode_all_soh_cursor(cursor: str):

    try:

        decoded = base64.b64decode(
            cursor.encode()
        ).decode()

        return json.loads(decoded)

    except Exception:

        raise HTTPException(
            status_code=400,
            detail="Invalid cursor"
        )


# ==========================================================
# LATEST SOH FOR ALL VEHICLES
# ==========================================================

@router.get("/daily-soh/all-soh")
async def latest_soh_all_vehicles(
    request: Request,

    registration_number: Optional[str] = Query(None),

    vendor: Optional[str] = Query(None),

    spv: Optional[str] = Query(None),

    source: Optional[str] = Query(None),

    company_name: Optional[str] = Query(None),

    depot: Optional[str] = Query(None),

    start_date: Optional[date] = Query(None),

    end_date: Optional[date] = Query(None),

    cursor: Optional[str] = Query(None),

    limit: int = Query(
        DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT
    ),

    db: Session = Depends(get_db),
):

    start_time_api = time.time()

    client_host = request.client.host

    try:

        # ======================================================
        # VEHICLE MASTER FILTERS
        # ======================================================

        vehicle_filters = []

        vehicle_params = {}

        if registration_number:

            registration_number = validate_registration(
                registration_number
            )

            vehicle_filters.append(
                "v.registration_number = :registration_number"
            )

            vehicle_params["registration_number"] = (
                registration_number
            )

        if spv:

            vehicle_filters.append(
                "v.project_name ILIKE :spv"
            )

            vehicle_params["spv"] = f"%{spv}%"

        if company_name:

            vehicle_filters.append(
                "v.company_name ILIKE :company_name"
            )

            vehicle_params["company_name"] = (
                f"%{company_name}%"
            )

        if depot:

            vehicle_filters.append(
                "v.depot ILIKE :depot"
            )

            vehicle_params["depot"] = f"%{depot}%"

        # ======================================================
        # CURSOR PAGINATION
        # ======================================================

        if cursor:

            cursor_data = decode_all_soh_cursor(
                cursor
            )

            vehicle_filters.append(
                """
                (
                    v.updated_date < :cursor_updated_date

                    OR (

                        v.updated_date = :cursor_updated_date

                        AND v.registration_number > :cursor_registration_number
                    )
                )
                """
            )

            vehicle_params["cursor_updated_date"] = (
                cursor_data["updated_date"]
            )

            vehicle_params["cursor_registration_number"] = (
                cursor_data["registration_number"]
            )

        vehicle_where_clause = ""

        if vehicle_filters:

            vehicle_where_clause = (
                "WHERE " + " AND ".join(vehicle_filters)
            )

        # ======================================================
        # FETCH VEHICLES
        # ======================================================

        vehicle_query = text(f"""
        SELECT
            v.registration_number,
            v.project_name,
            v.company_name,
            v.depot,
            v.updated_date

        FROM dashboard_vehicle v

        {vehicle_where_clause}

        ORDER BY
            v.updated_date DESC,
            v.registration_number ASC

        LIMIT :limit_plus_one
        """)

        vehicle_params["limit_plus_one"] = limit + 1

        logger.info(
            f"{client_host} - Fetching vehicle master data"
        )

        vehicle_result = db.execute(
            vehicle_query,
            vehicle_params
        )

        vehicle_rows = vehicle_result.mappings().all()

        # ======================================================
        # PAGINATION
        # ======================================================

        has_next = len(vehicle_rows) > limit

        if has_next:

            next_row = vehicle_rows[limit]

            next_cursor = encode_all_soh_cursor(
                next_row["updated_date"],
                next_row["registration_number"]
            )

            vehicle_rows = vehicle_rows[:limit]

        else:

            next_cursor = None

        # ======================================================
        # CREATE VEHICLE MAP
        # ======================================================

        vehicle_map = {}

        registration_numbers = []

        for row in vehicle_rows:

            reg = row["registration_number"]

            registration_numbers.append(reg)

            spv_name = clean(
                row.get("project_name")
            )

            mapped_vendor = get_vendor_from_spv(
                spv_name
            )

            vehicle_map[reg] = {

                "registration_number": reg,

                "vendor": mapped_vendor,

                "spv": spv_name,

                "company_name": clean(
                    row.get("company_name")
                ),

                "depot": clean(
                    row.get("depot")
                ),

                "soh": None,

                "odometer": None,

                "health_status": None,

                "source": None,

                "dt": None,
            }

        # ======================================================
        # NO VEHICLES
        # ======================================================

        if not registration_numbers:

            return JSONResponse(
                content={
                    "data": [],
                    "count": 0,
                    "pagination": {
                        "limit": limit,
                        "has_next": False,
                        "next_cursor": None
                    },
                    "metrics": {
                        "execution_time_seconds": round(
                            time.time() - start_time_api,
                            3
                        )
                    }
                }
            )

        # ======================================================
        # REGISTRATION FILTER
        # ======================================================

        reg_list = ",".join(
            [f"'{r}'" for r in registration_numbers]
        )

        # ======================================================
        # SOURCE FILTER
        # ======================================================

        source_filter = ""
        if source:
            # Explicit source provided
            source_filter = f"AND source = '{source}'"
        elif vendor or spv:
            # Apply default source based on SPV or vendor
            default_src = get_default_source(vendor, spv)
            if default_src:
                source_filter = f"AND source = '{default_src}'"

        # ======================================================
        # DEFAULT:
        # yesterday -> fallback latest
        # ======================================================

        if not start_date and not end_date:

            soh_query = f"""
            WITH ranked_data AS (

                SELECT
                    registration_number,
                    soh,
                    odometer,
                    health_status,
                    source,
                    dt,

                    ROW_NUMBER() OVER (
                        PARTITION BY registration_number
                        ORDER BY
                            CASE
                                WHEN dt = DATE '{yesterday_ist()}'
                                THEN 0
                                ELSE 1
                            END,
                            dt DESC
                    ) AS rn

                FROM {TABLE}

                WHERE
                    soh IS NOT NULL
                    AND registration_number IN ({reg_list})
                    {source_filter}
            )

            SELECT
                registration_number,
                soh,
                odometer,
                health_status,
                source,
                dt

            FROM ranked_data

            WHERE rn = 1
            """

        # ======================================================
        # DATE RANGE:
        # latest SOH inside range
        # ======================================================

        else:

            date_filters = []

            if start_date:

                date_filters.append(
                    f"dt >= DATE '{start_date}'"
                )

            if end_date:

                date_filters.append(
                    f"dt <= DATE '{end_date}'"
                )

            date_filter_clause = (
                " AND ".join(date_filters)
            )

            soh_query = f"""
            WITH ranked_data AS (

                SELECT
                    registration_number,
                    soh,
                    odometer,
                    health_status,
                    source,
                    dt,

                    ROW_NUMBER() OVER (
                        PARTITION BY registration_number
                        ORDER BY dt DESC
                    ) AS rn

                FROM {TABLE}

                WHERE
                    {date_filter_clause}
                    AND soh IS NOT NULL
                    AND registration_number IN ({reg_list})
                    {source_filter}
            )

            SELECT
                registration_number,
                soh,
                odometer,
                health_status,
                source,
                dt

            FROM ranked_data

            WHERE rn = 1
            """

        # ======================================================
        # FETCH SOH DATA
        # ======================================================

        logger.info(
            f"{client_host} - Fetching SOH data"
        )

        soh_rows = athena.execute_query(
            soh_query
        )

        soh_rows = [
            convert_row_types(r)
            for r in soh_rows
        ]

        # ======================================================
        # MAP SOH TO VEHICLES
        # ======================================================

        for soh in soh_rows:

            reg = soh["registration_number"]

            if reg in vehicle_map:

                vehicle_map[reg]["soh"] = (
                    soh.get("soh")
                )

                vehicle_map[reg]["odometer"] = (
                    soh.get("odometer")
                )

                vehicle_map[reg]["health_status"] = (
                    soh.get("health_status")
                )

                vehicle_map[reg]["source"] = (
                    soh.get("source")
                )

                vehicle_map[reg]["dt"] = (
                    soh.get("dt")
                )

        # ======================================================
        # FINAL DATA
        # ======================================================

        final_data = list(vehicle_map.values())

        if vendor:

            final_data = [

                row for row in final_data

                if row.get("vendor")
                and row.get("vendor").lower()
                == vendor.lower()
            ]

        duration_api = (
            time.time() - start_time_api
        )

        logger.info(
            f"{client_host} - Returned {len(final_data)} vehicles in {duration_api:.3f}s"
        )

        return JSONResponse(
            content={

                "data": final_data,

                "count": len(final_data),

                "pagination": {

                    "limit": limit,

                    "has_next": has_next,

                    "next_cursor": next_cursor
                },

                "metrics": {

                    "execution_time_seconds": round(
                        duration_api,
                        3
                    )
                }
            }
        )

    except HTTPException as e:

        logger.warning(
            f"{client_host} - HTTP error: {e.detail}"
        )

        raise e

    except Exception as e:

        logger.error(
            f"{client_host} - Unexpected error: {str(e)}",
            exc_info=True
        )

        raise HTTPException(
            status_code=500,
            detail="Internal server error"
        )



        