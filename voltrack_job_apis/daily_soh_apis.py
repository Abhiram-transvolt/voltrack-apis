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


def validate_registration(reg: str) -> str:
    reg = reg.upper()
    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")
    return reg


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
        filters.append(f"vendor = '{vendor}'")
    if spv:
        filters.append(f"spv = '{spv}'")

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
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(200, le=2000)
):
    start_time_api = time.time()
    client_host = request.client.host

    try:
        filters = build_filters(registration_number, vendor, spv, start_date, end_date)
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