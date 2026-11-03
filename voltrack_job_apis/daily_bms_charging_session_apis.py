import base64
import binascii
import logging
import time
from datetime import date
from typing import Optional, Tuple

from fastapi import APIRouter, Query, HTTPException, Request

from fastapi.concurrency import run_in_threadpool
from aws_s3_service import AthenaService
from .parameter_validator import (
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_registration_number as validate_registration,
)

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_silver".daily_distance'

logger = logging.getLogger("daily_bms_charging_session_api")
logger.setLevel(logging.INFO)


def encode_cursor(dt: str, registration_number: str) -> str:
    raw = f"{dt}|{registration_number}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> Tuple[str, str]:
    try:
        decoded = base64.b64decode(
            cursor.encode("ascii"), altchars=b"-_", validate=True
        ).decode()
        cursor_date, registration_number = decoded.split("|", 1)
        parsed_date = date.fromisoformat(cursor_date)
    except (binascii.Error, UnicodeDecodeError, UnicodeEncodeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid cursor")

    if parsed_date.isoformat() != cursor_date:
        raise HTTPException(status_code=400, detail="Invalid cursor date format")

    validated_registration = validate_registration(registration_number)
    if validated_registration is None:
        raise HTTPException(status_code=400, detail="Invalid cursor registration number")
    return cursor_date, validated_registration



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
    limit: int = Query(100, ge=1, le=1000, description="Items per page"),
    cursor: Optional[str] = Query(None, description="Cursor from the previous response; takes precedence over page.")
):
    """
    Fetches daily bms charging session distance records with filtering and pagination.
    """
    start_time = time.time()
    logger.debug("Executing daily BMS charging session query")

    # Validate combinations
    if start_date and end_date and end_date < start_date:
        raise HTTPException(
            status_code=400,
            detail="end_date must not be earlier than start_date.",
        )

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
    cursor_filter = ""
    if cursor is not None:
        cursor_date, cursor_registration = decode_cursor(cursor)
        cursor_filter = f"""
        WHERE (
            dt < DATE '{cursor_date}'
            OR (
                dt = DATE '{cursor_date}'
                AND registration_number > '{cursor_registration}'
            )
        )
        """
        offset = 0

    query = f"""
        WITH filtered_data AS (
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
        )
        SELECT *
        FROM filtered_data
        {cursor_filter}
        ORDER BY dt DESC, registration_number ASC
        OFFSET {offset} LIMIT {limit + 1}
    """

    try:
        raw_rows = await run_in_threadpool(athena.execute_query, query)
        
        total_records = int(raw_rows[0].get("full_count", len(raw_rows))) if raw_rows else 0
        total_pages = (total_records + limit - 1) // limit if total_records > 0 else 0

        has_more = len(raw_rows) > limit
        rows = raw_rows[:limit]
        next_cursor = None
        if has_more and rows:
            last_row = rows[-1]
            next_cursor = encode_cursor(str(last_row["dt"])[:10], last_row["registration_number"])

        for r in rows:
            r.pop('full_count', None)
            
        rows = [convert_row_types(r) for r in rows]
        
        execution_time = round(time.time() - start_time, 2)
        
        return {
            "status": "success",
            "message": "Data retrieved successfully.",
            "data": rows,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit,
            },
            "metadata": {
                "total_records": total_records,
                "page": None if cursor is not None else page,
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
