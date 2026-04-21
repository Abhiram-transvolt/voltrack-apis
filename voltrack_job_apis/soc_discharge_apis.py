from fastapi import APIRouter, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import logging
import time

from aws_s3_service import AthenaService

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

def default_date() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()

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

    if not start_date and not end_date:
        filters.append(f"dt = DATE '{default_date()}'")
    else:
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")
        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")

    if registration_number:
        filters.append(f"registration_number = '{sanitize(registration_number)}'")
    if vendor:
        filters.append(f"vendor = '{sanitize(vendor)}'")
    if spv:
        filters.append(f"spv = '{sanitize(spv)}'")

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