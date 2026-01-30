from fastapi import APIRouter, Query, HTTPException
from aws_s3_service import AthenaService
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

router = APIRouter()

@router.get("/telemetry")
def get_bms_and_location(
    registration_number: str = Query(..., description="Vehicle registration number"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(..., description="SPV name"),
    vendor: str = Query(..., description="Vendor name"),
    limit: int = Query(default=1000, le=10000, description="Max records per table")
):
    """
    Get combined BMS and Location data for a vehicle within date range
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    athena = AthenaService()
    
    # Query 1: Location data
    location_query = f"""
    SELECT registration_number,gps_time,event_datetime,latitude,longitude,altitude,head,speed,vendor,spv
    FROM "unified"."location"
    WHERE spv = '{spv}'
      AND lower(vendor) = lower('{vendor}')
      AND registration_number = '{registration_number}'
      AND gps_time >= CAST(to_unixtime(TIMESTAMP '{start_date} 00:00:00' AT TIME ZONE 'Asia/Kolkata') * 1000 AS BIGINT)
      AND gps_time <  CAST(to_unixtime(TIMESTAMP '{end_date} 23:59:59' AT TIME ZONE 'Asia/Kolkata') * 1000 AS BIGINT)
      AND gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    # Query 2: BMS data
    bms_query = f"""
    SELECT registration_number,gps_time,event_datetime,voltage,current,spv,soh,vendor,charge_cycles,soc
    FROM "unified"."bms"
    WHERE spv = '{spv}'
      AND lower(vendor) = lower('{vendor}')
      AND registration_number = '{registration_number}'
      AND gps_time >= CAST(to_unixtime(TIMESTAMP '{start_date} 00:00:00') * 1000 AS BIGINT)
      AND gps_time <  CAST(to_unixtime(TIMESTAMP '{end_date} 23:59:59') * 1000 AS BIGINT)
      AND gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        # Execute both queries in parallel
        with ThreadPoolExecutor(max_workers=2) as executor:
            # Submit both queries simultaneously
            location_future = executor.submit(athena.execute_query, location_query)
            bms_future = executor.submit(athena.execute_query, bms_query)
            
            # Wait for both to complete
            location_data = location_future.result()
            bms_data = bms_future.result()
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "location": {
                "data": location_data,
                "count": len(location_data)
            },
            "bms": {
                "data": bms_data,
                "count": len(bms_data)
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/location")
def get_location(
    registration_number: str = Query(..., description="Vehicle registration number"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(..., description="SPV name"),
    vendor: str = Query(..., description="Vendor name"),
    limit: int = Query(default=1000, le=10000, description="Max records to return")
):
    """
    Get Location data for a vehicle within date range
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    athena = AthenaService()
    
    location_query = f"""
    SELECT registration_number,gps_time,event_datetime,latitude,longitude,altitude,head,speed,vendor,spv
    FROM "unified"."location"
    WHERE spv = '{spv}'
      AND lower(vendor) = lower('{vendor}')
      AND registration_number = '{registration_number}'
      AND gps_time >= CAST(to_unixtime(TIMESTAMP '{start_date} 00:00:00' AT TIME ZONE 'Asia/Kolkata') * 1000 AS BIGINT)
      AND gps_time <  CAST(to_unixtime(TIMESTAMP '{end_date} 23:59:59' AT TIME ZONE 'Asia/Kolkata') * 1000 AS BIGINT)
      AND gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        location_data = athena.execute_query(location_query)
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "data": location_data,
            "count": len(location_data)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/bms")
def get_bms(
    registration_number: str = Query(..., description="Vehicle registration number"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(..., description="SPV name"),
    vendor: str = Query(..., description="Vendor name"),
    limit: int = Query(default=1000, le=10000, description="Max records to return")
):
    """
    Get BMS data for a vehicle within date range
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    athena = AthenaService()
    
    bms_query = f"""
    SELECT registration_number,gps_time,event_datetime,voltage,current,spv,soh,vendor,charge_cycles
    FROM "unified"."bms"
    WHERE spv = '{spv}'
      AND lower(vendor) = lower('{vendor}')
      AND registration_number = '{registration_number}'
      AND gps_time >= CAST(to_unixtime(TIMESTAMP '{start_date} 00:00:00' AT TIME ZONE 'Asia/Kolkata') * 1000 AS BIGINT)
      AND gps_time <  CAST(to_unixtime(TIMESTAMP '{end_date} 23:59:59' AT TIME ZONE 'Asia/Kolkata') * 1000 AS BIGINT)
      AND gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        bms_data = athena.execute_query(bms_query)
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "data": bms_data,
            "count": len(bms_data)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")