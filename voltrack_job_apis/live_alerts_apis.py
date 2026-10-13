from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import Optional
from datetime import datetime, timedelta, timezone
from .parameter_validator import (
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_date_range,
    validate_registration_number,
)
import logging
import time

from .db_connection import get_telemetry_db

router = APIRouter()
logger = logging.getLogger("live_alerts_api")

IST = timezone(timedelta(hours=5, minutes=30))

def sanitize(value: str) -> str:
    return value.replace("'", "") if value else value



@router.get("/livealerts")
async def get_live_alerts(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    rule: Optional[str] = Query(None, description="e.g., Overspeed, OverTemperature, SOCLow"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    limit: int = Query(100, le=2000),
    db: Session = Depends(get_telemetry_db)
):
    start_api = time.time()
    logger.debug(f"Request /livealerts from {request.client.host}")

    validate_date_range(start_date, end_date)

    filters = []
    params = {}
    
    if registration_number:
        filters.append("registration_number = :reg")
        params["reg"] = validate_registration_number(registration_number)
    
    if vendor:
        filters.append("vendor = :vendor")
        params["vendor"] = validate_vendor(vendor)
        
    if spv:
        filters.append("spv = :spv")
        params["spv"] = validate_spv(spv)
        
    if rule:
        filters.append("rule = :rule")
        params["rule"] = sanitize(rule)
        
    if start_date:
        try:
            # Parse start_date and convert to epoch milliseconds (IST)
            dt_ist = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
            start_epoch = int(dt_ist.astimezone(timezone.utc).timestamp() * 1000)
            filters.append("triggered_at >= :start_date")
            params["start_date"] = start_epoch
        except ValueError:
            raise HTTPException(status_code=400, detail="start_date must be in YYYY-MM-DD format")
            
    if end_date:
        try:
            # Parse end_date and convert to epoch milliseconds (IST) end of day
            dt_ist = datetime.strptime(f"{end_date} 23:59:59", "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
            end_epoch = int(dt_ist.astimezone(timezone.utc).timestamp() * 1000)
            filters.append("triggered_at <= :end_date")
            params["end_date"] = end_epoch
        except ValueError:
            raise HTTPException(status_code=400, detail="end_date must be in YYYY-MM-DD format")

    where_clause = ""
    if filters:
        where_clause = "WHERE " + " AND ".join(filters)

    params["limit"] = limit

    query = f"""
        SELECT 
            vendor,
            spv,
            registration_number,
            rule,
            triggered_at,
            received_at,
            data
        FROM live_alerts
        {where_clause}
        ORDER BY triggered_at DESC
        LIMIT :limit
    """

    try:
        result = db.execute(text(query), params)
        rows = []
        for r in result:
            rows.append({
                "vendor": r[0],
                "spv": r[1],
                "registration_number": r[2],
                "rule": r[3],
                "triggered_at": r[4].isoformat() if hasattr(r[4], 'isoformat') else r[4],
                "received_at": r[5].isoformat() if hasattr(r[5], 'isoformat') else r[5],
                "data": r[6]
            })

        duration_api = round(time.time() - start_api, 3)
        return JSONResponse({
            "data": rows,
            "metrics": {"execution_time_seconds": duration_api}
        })
    except Exception as e:
        logger.error(f"Error in /livealerts: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
