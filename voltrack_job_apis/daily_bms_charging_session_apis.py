from fastapi import APIRouter, Query, HTTPException, Request
from typing import Optional
from datetime import date
import re
import logging
import time

from fastapi.concurrency import run_in_threadpool
from aws_s3_service import AthenaService
from .parameter_validator import (
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv
)

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_silver".daily_distance'

logger = logging.getLogger("daily_bms_charging_session_api")
logger.setLevel(logging.INFO)

REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")

def validate_registration(reg: str) -> str:
    reg = reg.upper()
    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")
    return reg






def convert_row_types(row: dict) -> dict:
    """Converts row values to correct types before JSON serialization."""
    return {
        "registration_number": row.get("registration_number"),
        "haversine_distance_km": float(row["haversine_distance_km"]) if row.get("haversine_distance_km") is not None else None,
        "odometer_distance_km": float(row["odometer_distance_km"]) if row.get("odometer_distance_km") is not None else None,
        "distance_km": float(row["distance_km"]) if row.get("distance_km") is not None else None,
        "distance_source": row.get("distance_source"),
        "start_odometer": float(row["start_odometer"]) if row.get("start_odometer") is not None else None,
        "end_odometer": float(row["end_odometer"]) if row.get("end_odometer") is not None else None,
        "dt": row.get("dt"),
        "vendor": row.get("vendor"),
        "spv": row.get("spv"),
    }

@router.get("/daily-distance-baseline")
async def get_daily_bms_charging_session(
    request: Request,
    start_date: Optional[date] = Query(None, description="Start date (YYYY-MM-DD). If provided, returns data from this date onwards."),
    end_date: Optional[date] = Query(None, description="End date (YYYY-MM-DD). If provided, returns data up to this date."),
    spv: Optional[str] = Query(None, description="Filter by SPV name (e.g., 'ULTRATECH')."),
    vendor: Optional[str] = Query(None, description="Filter by vendor name (e.g., 'intangles')."),
    registration_number: Optional[str] = Query(None, description="Filter by vehicle registration number (e.g., 'MH12AB1234')."),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(100, ge=1, le=1000, description="Items per page")
):
    """
    Fetches daily bms charging session distance records with filtering and pagination.
    """
    start_time = time.time()
    logger.info("Executing daily BMS charging session query")

    # Validate combinations
    
    filters = []
    
    if registration_number:
        filters.append(f"registration_number = '{validate_registration(registration_number)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if start_date:
        filters.append(f"dt >= DATE '{start_date.isoformat()}'")
    if end_date:
        filters.append(f"dt <= DATE '{end_date.isoformat()}'")

    where_clause = " AND ".join(filters) if filters else "1=1"

    offset = (page - 1) * limit

    query = f"""
        SELECT 
            registration_number,
            haversine_distance_km,
            odometer_distance_km,
            distance_km,
            distance_source,
            start_odometer,
            end_odometer,
            dt,
            vendor,
            spv,
            COUNT(*) OVER() AS full_count
        FROM {TABLE}
        WHERE {where_clause}
        ORDER BY dt DESC, registration_number ASC
        OFFSET {offset} LIMIT {limit}
    """

    try:
        raw_rows = await run_in_threadpool(athena.execute_query, query)
        
        total_records = int(raw_rows[0]['full_count']) if raw_rows else 0
        total_pages = (total_records + limit - 1) // limit if total_records > 0 else 0

        # Remove the window function column before converting row types
        for r in raw_rows:
            r.pop('full_count', None)
            
        rows = [convert_row_types(r) for r in raw_rows]
        
        execution_time = round(time.time() - start_time, 2)
        
        return {
            "status": "success",
            "message": "Data retrieved successfully.",
            "data": rows,
            "metadata": {
                "total_records": total_records,
                "page": page,
                "limit": limit,
                "total_pages": total_pages,
                "execution_time_seconds": execution_time,
                "filters_applied": {
                    "start_date": start_date.isoformat() if start_date else None,
                    "end_date": end_date.isoformat() if end_date else None,
                    "spv": spv,
                    "vendor": vendor,
                    "registration_number": registration_number
                }
            }
        }
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
