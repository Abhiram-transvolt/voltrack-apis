from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import text
from .db_connection import get_db, get_jobs_clone_db
from typing import Optional
from datetime import datetime
from .parameter_validator import (
    validate_date_range,
    validate_registration_number,
    validate_spv_strict as validate_spv,
)

router = APIRouter()


@router.get("/speed-violation-summary")
def get_speed_violation_summary(
    vendor: str = Query(..., description="Vendor name (required)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional, defaults to 7 days ago)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional, defaults to today)"),
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    spv: Optional[str] = Query(default=None, description="SPV name (optional)"),
    page: int = Query(default=1, ge=1, description="Page number (default: 1)"),
    page_size: int = Query(default=100, ge=1, le=100, description="Items per page (default: 10, max: 100)"),
    db: Session = Depends(get_db)
):
    """
    Get speed violation summary data
    
    Required: vendor
    Optional: start_date, end_date, registration_number, spv
    If dates not provided, returns last 7 days of data
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause
        where_clauses = []
        params = {}
        
        # Required: vendor
        where_clauses.append("lower(vendor) = lower(:vendor)")
        params["vendor"] = vendor
        
        # Date range (default to last 7 days if not provided)
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                start_datetime = datetime.combine(start_dt.date(), datetime.min.time())
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
        else:
            # Default: 7 days ago
            from datetime import timedelta
            start_datetime = datetime.now() - timedelta(days=7)
            start_datetime = datetime.combine(start_datetime.date(), datetime.min.time())
        
        where_clauses.append("start_time >= :start_datetime")
        params["start_datetime"] = start_datetime
        
        if end_date:
            try:
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                end_datetime = datetime.combine(end_dt.date(), datetime.max.time())
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        else:
            # Default: today
            end_datetime = datetime.now()
            end_datetime = datetime.combine(end_datetime.date(), datetime.max.time())
        
        where_clauses.append("end_time <= :end_datetime")
        params["end_datetime"] = end_datetime
        
        # Optional: registration_number
        if registration_number:
            where_clauses.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)
        
        # Optional: spv
        if spv:
            where_clauses.append("spv = :spv")
            params["spv"] = validate_spv(spv)
        
        # Build final query
        where_clause = " AND ".join(where_clauses)
        
        # Get total count
        count_query = text(f"""
            SELECT COUNT(*) as total
            FROM speed_violation_summary
            WHERE {where_clause}
        """)
        
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
        
        # Main query with pagination
        query = text(f"""
            SELECT 
                registration_number,
                vendor,
                spv,
                start_time,
                end_time,
                duration,
                start_speed,
                max_speed,
                max_speed_time,
                speed_threshold,
                latitude,
                longitude,
                gps_time,
                readings_count
            FROM speed_violation_summary
            WHERE {where_clause}
            ORDER BY start_time DESC
            LIMIT :limit OFFSET :offset
        """)
        
        params['limit'] = page_size
        params['offset'] = offset
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
     
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": {
                "vendor": vendor,
                "registration_number": registration_number,
                "spv": spv,
                "start_date": start_date,
                "end_date": end_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")


@router.get("/low-soc-sessions")
def get_low_soc_sessions(
    vendor: str = Query(..., description="Vendor name (required)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional, defaults to 7 days ago)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional, defaults to today)"),
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    spv: Optional[str] = Query(default=None, description="SPV name (optional)"),
    page: int = Query(default=1, ge=1, description="Page number (default: 1)"),
    page_size: int = Query(default=100, ge=1, description="Items per page (default: 100, max: 100)"),
    db: Session = Depends(get_db)
):
    """
    Get low SOC (State of Charge) sessions data
    
    Required: vendor
    Optional: start_date, end_date, registration_number, spv
    If dates not provided, returns last 7 days of data
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause
        where_clauses = []
        params = {}
        
        # Required: vendor
        where_clauses.append("lower(vendor) = lower(:vendor)")
        params["vendor"] = vendor
        
        # Date range (default to last 7 days if not provided)
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                start_datetime = datetime.combine(start_dt.date(), datetime.min.time())
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
        else:
            # Default: 7 days ago
            from datetime import timedelta
            start_datetime = datetime.now() - timedelta(days=7)
            start_datetime = datetime.combine(start_datetime.date(), datetime.min.time())
        
        where_clauses.append("start_time >= :start_datetime")
        params["start_datetime"] = start_datetime
        
        if end_date:
            try:
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                end_datetime = datetime.combine(end_dt.date(), datetime.max.time())
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        else:
            # Default: today
            end_datetime = datetime.now()
            end_datetime = datetime.combine(end_datetime.date(), datetime.max.time())
        
        where_clauses.append("end_time <= :end_datetime")
        params["end_datetime"] = end_datetime
        
        # Optional: registration_number
        if registration_number:
            where_clauses.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)
        
        # Optional: spv
        if spv:
            where_clauses.append("spv = :spv")
            params["spv"] = validate_spv(spv)
        
        # Build final query
        where_clause = " AND ".join(where_clauses)
        
        # Get total count
        count_query = text(f"""
            SELECT COUNT(*) as total
            FROM low_soc_sessions
            WHERE {where_clause}
        """)
        
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
        
        # Main query with pagination
        query = text(f"""
            SELECT 
                registration_number,
                vendor,
                spv,
                start_time,
                end_time,
                duration,
                start_soc,
                minimum_soc,
                lowest_soc_time,
                readings_count,
                charging_status
            FROM low_soc_sessions
            WHERE {where_clause}
            ORDER BY start_time DESC
            LIMIT :limit OFFSET :offset
        """)
        
        params['limit'] = page_size
        params['offset'] = offset
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": {
                "vendor": vendor,
                "registration_number": registration_number,
                "spv": spv,
                "start_date": start_date,
                "end_date": end_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")


@router.get("/soc-jump-drop")
def get_soc_jump_drop(
    vendor: str = Query(..., description="Vendor name (required)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional, defaults to 7 days ago)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional, defaults to today)"),
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    spv: Optional[str] = Query(default=None, description="SPV name (optional)"),
    event_type: Optional[str] = Query(default=None, description="Event type: JUMP or DROP (optional)"),
    page: int = Query(default=1, ge=1, description="Page number (default: 1)"),
    page_size: int = Query(default=100, ge=1, le=100, description="Items per page (default: 100, max: 100)"),
    db: Session = Depends(get_db)
):
    """
    Get SOC (State of Charge) jump/drop events data
    
    Required: vendor
    Optional: start_date, end_date, registration_number, spv, event_type
    If dates not provided, returns last 7 days of data
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause
        where_clauses = []
        params = {}
        
        # Required: vendor
        where_clauses.append("lower(vendor) = lower(:vendor)")
        params["vendor"] = vendor
        
        # Date range (default to last 7 days if not provided)
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                start_datetime = datetime.combine(start_dt.date(), datetime.min.time())
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
        else:
            # Default: 7 days ago
            from datetime import timedelta
            start_datetime = datetime.now() - timedelta(days=7)
            start_datetime = datetime.combine(start_datetime.date(), datetime.min.time())
        
        where_clauses.append("time_before >= :start_datetime")
        params["start_datetime"] = start_datetime
        
        if end_date:
            try:
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                end_datetime = datetime.combine(end_dt.date(), datetime.max.time())
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        else:
            # Default: today
            end_datetime = datetime.now()
            end_datetime = datetime.combine(end_datetime.date(), datetime.max.time())
        
        where_clauses.append("time_after <= :end_datetime")
        params["end_datetime"] = end_datetime
        
        # Optional: registration_number
        if registration_number:
            where_clauses.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)
        
        # Optional: spv
        if spv:
            where_clauses.append("spv = :spv")
            params["spv"] = validate_spv(spv)
        
        # Optional: event_type
        if event_type:
            where_clauses.append("upper(event_type) = upper(:event_type)")
            params["event_type"] = event_type
        
        # Build final query
        where_clause = " AND ".join(where_clauses)
        
        # Get total count
        count_query = text(f"""
            SELECT COUNT(*) as total
            FROM soc_jump_drop
            WHERE {where_clause}
        """)
        
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
        
        # Main query with pagination
        query = text(f"""
            SELECT 
                registration_number,
                vendor,
                spv,
                event_type,
                soc_before,
                soc_after,
                soc_change,
                time_before,
                time_after,
                gps_time_before,
                gps_time_after,
                time_delta_seconds,
                charging_status,
                soc_threshold_pct,
                time_window_seconds
            FROM soc_jump_drop
            WHERE {where_clause}
            ORDER BY time_before DESC
            LIMIT :limit OFFSET :offset
        """)
        
        params['limit'] = page_size
        params['offset'] = offset
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": {
                "vendor": vendor,
                "registration_number": registration_number,
                "spv": spv,
                "event_type": event_type,
                "start_date": start_date,
                "end_date": end_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")


@router.get("/energy-efficiency")
def get_energy_efficiency(
    spv: str = Query(..., description="SPV name (required)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional, defaults to 7 days ago)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional, defaults to today)"),
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    vendor: Optional[str] = Query(default=None, description="Vendor name (optional)"),
    page: int = Query(default=1, ge=1, description="Page number (default: 1)"),
    page_size: int = Query(default=100, ge=1, le=100, description="Items per page (default: 100, max: 100)"),
    db: Session = Depends(get_db)
):
    """
    Get energy efficiency data
    
    Required: spv
    Optional: start_date, end_date, registration_number, vendor
    If dates not provided, returns last 7 days of data
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause
        where_clauses = []
        params = {}
        
        # Required: spv
        where_clauses.append("spv = :spv")
        params["spv"] = validate_spv(spv)
        
        # Date range (default to last 7 days if not provided)
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                where_clauses.append("efficiency_date >= :start_date")
                params["start_date"] = start_dt.date()
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
        else:
            # Default: 7 days ago
            from datetime import timedelta
            start_dt = datetime.now() - timedelta(days=7)
            where_clauses.append("efficiency_date >= :start_date")
            params["start_date"] = start_dt.date()
        
        if end_date:
            try:
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                where_clauses.append("efficiency_date <= :end_date")
                params["end_date"] = end_dt.date()
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        else:
            # Default: today
            end_dt = datetime.now()
            where_clauses.append("efficiency_date <= :end_date")
            params["end_date"] = end_dt.date()
        
        # Optional: registration_number
        if registration_number:
            where_clauses.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)
        
        # Optional: vendor
        if vendor:
            where_clauses.append("lower(vendor) = lower(:vendor)")
            params["vendor"] = vendor
        
        # Build final query
        where_clause = " AND ".join(where_clauses)
        
        # Get total count
        count_query = text(f"""
            SELECT COUNT(*) as total
            FROM energy_efficiency
            WHERE {where_clause}
        """)
        
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
        
        # Main query with pagination
        query = text(f"""
            SELECT 
                registration_number,
                efficiency_date,
                vendor,
                spv,
                energy_consumed_kwh,
                battery_capacity_kwh,
                total_discharge_percent,
                distance_km,
                gps_points_count,
                energy_efficiency_kwh_per_km,
                soc_efficiency_percent_per_km,
                start_time,
                end_time,
                soc_readings_count,
                average_soc,
                end_soc,
                start_soc
            FROM energy_efficiency
            WHERE {where_clause}
            ORDER BY efficiency_date DESC
            LIMIT :limit OFFSET :offset
        """)
        
        params['limit'] = page_size
        params['offset'] = offset
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": {
                "spv": spv,
                "registration_number": registration_number,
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


@router.get("/charging-sessions")
def get_charging_sessions(
    spv: str = Query(..., description="SPV name (required)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional, defaults to 7 days ago)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional, defaults to today)"),
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    vendor: Optional[str] = Query(default=None, description="Vendor name (optional)"),
    charging_type: Optional[str] = Query(default=None, description="Charging type (optional)"),
    page: int = Query(default=1, ge=1, description="Page number (default: 1)"),
    page_size: int = Query(default=100, ge=1, le=100, description="Items per page (default: 100, max: 100)"),
    db: Session = Depends(get_db)
):
    """
    Get charging sessions data
    
    Required: spv
    Optional: start_date, end_date, registration_number, vendor, charging_type
    If dates not provided, returns last 7 days of data
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause
        where_clauses = []
        params = {}
        
        # Required: spv
        where_clauses.append("spv = :spv")
        params["spv"] = validate_spv(spv)
        
        # Date range (default to last 7 days if not provided)
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                where_clauses.append("session_date >= :start_date")
                params["start_date"] = start_dt.date()
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
        else:
            # Default: 7 days ago
            from datetime import timedelta
            start_dt = datetime.now() - timedelta(days=7)
            where_clauses.append("session_date >= :start_date")
            params["start_date"] = start_dt.date()
        
        if end_date:
            try:
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                where_clauses.append("session_date <= :end_date")
                params["end_date"] = end_dt.date()
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        else:
            # Default: today
            end_dt = datetime.now()
            where_clauses.append("session_date <= :end_date")
            params["end_date"] = end_dt.date()
        
        # Optional: registration_number
        if registration_number:
            where_clauses.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)
        
        # Optional: vendor
        if vendor:
            where_clauses.append("lower(vendor) = lower(:vendor)")
            params["vendor"] = vendor
        
        # Optional: charging_type
        if charging_type:
            where_clauses.append("charging_type = :charging_type")
            params["charging_type"] = charging_type
        
        # Build final query
        where_clause = " AND ".join(where_clauses)
        
        # Get total count
        count_query = text(f"""
            SELECT COUNT(*) as total
            FROM charging_sessions
            WHERE {where_clause}
        """)
        
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
        
        # Main query with pagination
        query = text(f"""
            SELECT 
                registration_number,
                vendor,
                spv,
                session_date,
                start_datetime,
                end_datetime,
                duration_minutes,
                start_soc,
                end_soc,
                soc_gain,
                max_soc_reached,
                battery_capacity_kwh,
                energy_kwh,
                energy_per_soc,
                readings_count,
                merged_sessions_count,
                charging_efficiency,
                average_charging_power
            FROM charging_sessions
            WHERE {where_clause}
            ORDER BY session_date DESC, start_datetime DESC
            LIMIT :limit OFFSET :offset
        """)
        
        params['limit'] = page_size
        params['offset'] = offset
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": {
                "spv": spv,
                "registration_number": registration_number,
                "vendor": vendor,
                "charging_type": charging_type,
                "start_date": start_date,
                "end_date": end_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")


@router.get("/battery-voltages-temperature")
def get_battery_voltages_temperature(
    vendor: str = Query(..., description="Vendor name (required)"),
    start_date: Optional[str] = Query(default=None, description="Start date in format YYYY-MM-DD (optional, defaults to 7 days ago)"),
    end_date: Optional[str] = Query(default=None, description="End date in format YYYY-MM-DD (optional, defaults to today)"),
    registration_number: Optional[str] = Query(default=None, description="Vehicle registration number (optional)"),
    spv: Optional[str] = Query(default=None, description="SPV name (optional)"),
    page: int = Query(default=1, ge=1, description="Page number (default: 1)"),
    page_size: int = Query(default=100, ge=1, le=100, description="Items per page (default: 100, max: 100)"),
    db: Session = Depends(get_jobs_clone_db)
):
    """
    Get battery voltages and temperature data
    
    Required: vendor
    Optional: start_date, end_date, registration_number, spv
    If dates not provided, returns last 7 days of data
    """
    try:
        validate_date_range(start_date, end_date)

        # Build WHERE clause
        where_clauses = []
        params = {}
        
        # Required: vendor
        where_clauses.append("lower(vendor) = lower(:vendor)")
        params["vendor"] = vendor
        
        # Date range (default to last 7 days if not provided)
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                where_clauses.append("date >= :start_date")
                params["start_date"] = start_dt.date()
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
        else:
            # Default: 7 days ago
            from datetime import timedelta
            start_dt = datetime.now() - timedelta(days=7)
            where_clauses.append("date >= :start_date")
            params["start_date"] = start_dt.date()
        
        if end_date:
            try:
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                where_clauses.append("date <= :end_date")
                params["end_date"] = end_dt.date()
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
        else:
            # Default: today
            end_dt = datetime.now()
            where_clauses.append("date <= :end_date")
            params["end_date"] = end_dt.date()
        
        # Optional: registration_number
        if registration_number:
            where_clauses.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)
        
        # Optional: spv
        if spv:
            where_clauses.append("spv = :spv")
            params["spv"] = validate_spv(spv)
        
        # Build final query
        where_clause = " AND ".join(where_clauses)
        
        # Get total count
        count_query = text(f"""
            SELECT COUNT(*) as total
            FROM battery_voltages_temperature
            WHERE {where_clause}
        """)
        
        count_result = db.execute(count_query, params)
        total = count_result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
        
        # Main query with pagination
        query = text(f"""
            SELECT *
            FROM battery_voltages_temperature
            WHERE {where_clause}
            ORDER BY date DESC
            LIMIT :limit OFFSET :offset
        """)
        
        params['limit'] = page_size
        params['offset'] = offset
        
        result = db.execute(query, params)
        
        # Convert to list of dictionaries
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in result.fetchall()]
        
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "filters": {
                "vendor": vendor,
                "registration_number": registration_number,
                "spv": spv,
                "start_date": start_date,
                "end_date": end_date
            },
            "data": data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")
    
    