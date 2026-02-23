from .db_connection import raw_db_engine
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms, epoch_ms_to_ist_datetime
from typing import Optional, List, Dict
from fastapi import APIRouter, Query, HTTPException
from datetime import datetime
from sqlalchemy import text

router = APIRouter()


def _validate_params(
    vendor: str,
    spv: Optional[str],
    registration_number: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str]
):
    """Common validation for all raw parsed data endpoints."""
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    if spv is not None and len(spv) > 100:
        raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
    
    if registration_number is not None and len(registration_number) > 50:
        raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    
    if start_date:
        try:
            datetime.strptime(start_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="start_date must be in YYYY-MM-DD format")
    
    if end_date:
        try:
            datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="end_date must be in YYYY-MM-DD format")
    
    if start_date and end_date:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        if end_dt < start_dt:
            raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")


def get_raw_parsed_data(
    table_name: str,
    vendor: str,
    spv: Optional[str] = None,
    registration_number: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 100
) -> Dict:
    """
    Generic function to fetch data from raw parsed data tables with filters and pagination.
    
    Args:
        table_name: Name of the table to query
        vendor: Vendor name (required)
        spv: SPV filter (optional)
        registration_number: Registration number filter (optional)
        start_date: Start date in IST (YYYY-MM-DD format, optional)
        end_date: End date in IST (YYYY-MM-DD format, optional)
        page: Page number (default: 1)
        page_size: Number of records per page (default: 100)
    
    Returns:
        Dict with data, pagination info, and total count
    """
    with raw_db_engine.connect() as connection:
        # First, get total count
        count_query = f"SELECT COUNT(*) FROM {table_name} WHERE vendor = :vendor"
        count_params = {"vendor": vendor}
        
        if spv:
            count_query += " AND spv = :spv"
            count_params["spv"] = spv
        
        if registration_number:
            count_query += " AND registration_number = :registration_number"
            count_params["registration_number"] = registration_number
        
        if start_date:
            start_epoch = ist_start_to_epoch_ms(start_date)
            count_query += " AND gps_time >= :start_epoch"
            count_params["start_epoch"] = start_epoch
        
        if end_date:
            end_epoch = ist_end_to_epoch_ms(end_date)
            count_query += " AND gps_time <= :end_epoch"
            count_params["end_epoch"] = end_epoch
        
        result = connection.execute(text(count_query), count_params)
        total_count = result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total_count + page_size - 1) // page_size  # Ceiling division
        
        # Build query with filters
        query = f"SELECT * FROM {table_name} WHERE vendor = :vendor"
        params = {"vendor": vendor}
        
        # Add optional filters
        if spv:
            query += " AND spv = :spv"
            params["spv"] = spv
        
        if registration_number:
            query += " AND registration_number = :registration_number"
            params["registration_number"] = registration_number
        
        # Add date range filters (convert IST to epoch ms)
        if start_date:
            start_epoch = ist_start_to_epoch_ms(start_date)
            query += " AND gps_time >= :start_epoch"
            params["start_epoch"] = start_epoch
        
        if end_date:
            end_epoch = ist_end_to_epoch_ms(end_date)
            query += " AND gps_time <= :end_epoch"
            params["end_epoch"] = end_epoch
        
        query += " ORDER BY gps_time DESC LIMIT :limit OFFSET :offset"
        params["limit"] = page_size
        params["offset"] = offset
        
        result = connection.execute(text(query), params)
        columns = result.keys()
        results = []
        
        for row in result:
            record = dict(zip(columns, row))
            
            # Convert gps_time from epoch ms to IST datetime
            if record.get('gps_time'):
                record['gps_time_ist'] = epoch_ms_to_ist_datetime(record['gps_time'])
            
            results.append(record)
    
    return {
        "data": results,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_count": total_count,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_previous": page > 1
        }
    }


@router.get("/vcu-raw-parsed")
def get_vcu_raw_parsed_data_api(
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(100, ge=1, le=1000, description="Records per page (1-1000)")
):
    """
    Get VCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 100, max: 1000)
    """
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        result = get_raw_parsed_data(
            table_name="vcu_raw_parsed_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/bms-raw-parsed")
def get_bms_raw_parsed_data_api(
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)")
):
    """
    Get BMS raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 100, max: 1000)
    """
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        result = get_raw_parsed_data(
            table_name="bms_raw_parsed_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/mcu-raw-parsed")
def get_mcu_raw_parsed_data_api(
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)")
):
    """
    Get MCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 100, max: 1000)
    """
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        result = get_raw_parsed_data(
            table_name="mcu_raw_parsed_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")




 



