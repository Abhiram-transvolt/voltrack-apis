from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import text
from .db_connection import get_db
from api_auth_service import get_db as get_auth_db
from typing import Optional
from datetime import datetime, timedelta
from .parameter_validator import (
    validate_date_range,
    validate_registration_number,
    validate_spv_strict as validate_spv,
)
# from warnings import deprecated
from typing_extensions import deprecated

router = APIRouter()

@deprecated('This endpoint is deprecated and will be removed in future versions. Please use the new endpoints for vehicle SOH analytics.')
@router.get("/vehicle-soh-daily")
def get_vehicle_soh_daily(
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    spv: Optional[str] = Query(default=None, description="SPV name (optional)"),
    vendor: Optional[str] = Query(default=None, description="Vendor name (optional)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional)"),
    db: Session = Depends(get_db)
):
    """
    Get vehicle SOH (State of Health) daily analytics data
    
    If no parameters provided, returns all data from previous day.
    Otherwise filters based on provided parameters.
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause based on parameters
        where_clauses = []
        params = {}

        # Check if any filter parameter is provided
        has_filters = any([registration_number, spv, vendor, start_date, end_date])
        
        if not has_filters:
            # No parameters provided - get previous day's data
            yesterday = datetime.now().date() - timedelta(days=1)
            start_datetime = datetime.combine(yesterday, datetime.min.time())
            end_datetime = datetime.combine(yesterday, datetime.max.time())
            
            where_clauses.append("snapshot_datetime >= :start_datetime")
            where_clauses.append("snapshot_datetime <= :end_datetime")
            params["start_datetime"] = start_datetime
            params["end_datetime"] = end_datetime
        else:
            # Apply filters based on provided parameters
            if registration_number:
                where_clauses.append("registration_number = :registration_number")
                params["registration_number"] = validate_registration_number(registration_number)
            
            if spv:
                where_clauses.append("spv = :spv")
                params["spv"] = validate_spv(spv)
            
            if vendor:
                where_clauses.append("lower(vendor) = lower(:vendor)")
                params["vendor"] = vendor
            
            # Date filtering
            if start_date or end_date:
                # Validate date format
                if start_date:
                    try:
                        start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                        start_datetime = datetime.combine(start_dt.date(), datetime.min.time())
                        where_clauses.append("snapshot_datetime >= :start_datetime")
                        params["start_datetime"] = start_datetime
                    except ValueError:
                        raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
                
                if end_date:
                    try:
                        end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                        end_datetime = datetime.combine(end_dt.date(), datetime.max.time())
                        where_clauses.append("snapshot_datetime <= :end_datetime")
                        params["end_datetime"] = end_datetime
                    except ValueError:
                        raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        
        # Build final query
        where_clause = " AND ".join(where_clauses) if where_clauses else "1=1"
        
        query = text(f"""
            SELECT registration_number, vendor, spv, snapshot_datetime, soh, health_status, created_at
            FROM analytics_vehicle_soh_daily
            WHERE {where_clause}
            ORDER BY snapshot_datetime DESC, created_at DESC
        """)
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "count": len(data),
            "filters": {
                "registration_number": registration_number,
                "spv": spv,
                "vendor": vendor,
                "start_date": start_date,
                "end_date": end_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")


@router.get("/driver-assignment")
def get_driver_assignment(
    driver_code: Optional[str] = Query(default=None, description="Driver code (optional)"),
    horse_number: Optional[str] = Query(default=None, description="Horse number (optional)"),
    place: Optional[str] = Query(default=None, description="Place (optional)"),
    route: Optional[str] = Query(default=None, description="Route (optional)"),
    lr_number: Optional[str] = Query(default=None, description="LR number (optional)"),
    assigned_date: Optional[str] = Query(default=None, description="Assigned date in format YYYY-MM-DD (optional)"),
    db: Session = Depends(get_auth_db)
):
    """
    Get driver assignment details from horse_trolley_assignment table
    
    Returns all records if no filters provided, otherwise filters based on provided parameters.
    """
    try:
        # Build WHERE clause based on parameters
        where_clauses = []
        params = {}
        
        
        if driver_code:
            where_clauses.append("driver_code = :driver_code")
            params["driver_code"] = driver_code
        
        if horse_number:
            where_clauses.append("horse_number = :horse_number")
            params["horse_number"] = horse_number
        
        if place:
            where_clauses.append("lower(place) = lower(:place)")
            params["place"] = place
        
        if route:
            where_clauses.append("lower(route) = lower(:route)")
            params["route"] = route
        
        if lr_number:
            where_clauses.append("lr_number = :lr_number")
            params["lr_number"] = lr_number
        
        if assigned_date:
            try:
                date_obj = datetime.strptime(assigned_date, '%Y-%m-%d')
                start_datetime = datetime.combine(date_obj.date(), datetime.min.time())
                end_datetime = datetime.combine(date_obj.date(), datetime.max.time())
                where_clauses.append("assigned_date >= :start_datetime AND assigned_date <= :end_datetime")
                params["start_datetime"] = start_datetime
                params["end_datetime"] = end_datetime
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid assigned_date format. Use YYYY-MM-DD")
        
        # Build final query
        where_clause = " AND ".join(where_clauses) if where_clauses else "1=1"
        
        query = text(f"""
            SELECT id, assigned_date, driver_code, horse_number, place, route, lr_number
            FROM horse_trolley_assignment
            WHERE {where_clause}
            ORDER BY assigned_date DESC, id DESC
        """)

        db_name = db.execute(text("SELECT current_database()")).scalar()
        schema = db.execute(text("SHOW search_path")).scalar()

        print("DB NAME:", db_name)
        print("SEARCH PATH:", schema)



        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "count": len(data),
            "filters": {
                "driver_code": driver_code,
                "horse_number": horse_number,
                "place": place,
                "route": route,
                "lr_number": lr_number,
                "assigned_date": assigned_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")
    


