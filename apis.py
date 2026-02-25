from fastapi import APIRouter, Query, HTTPException
from aws_s3_service import AthenaService
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from fastapi import Query, HTTPException
from datetime import datetime
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms
from query_columns import get_location_columns, get_bms_columns, get_mcu_columns, get_vcu_columns
from fastapi import Query, HTTPException
from datetime import datetime
router = APIRouter()

@router.get("/telemetry")
def get_bms_and_location(
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(..., description="SPV name"),
    vendor: str = Query(..., description="Vendor name"),
    registration_number: str = Query(default=None, description="Vehicle registration number (optional)"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return")
):
    """
    Get combined Location + BMS + MCU data using nearest gps_time match with cursor pagination
    """

    # -------------------------
    # Validation
    # -------------------------
    # Check for empty parameters (required only)
    for field, name in [
        (start_date, "start_date"),
        (end_date, "end_date"),
        (spv, "spv"),
        (vendor, "vendor"),
    ]:
        if not field or not field.strip():
            raise HTTPException(
                status_code=400,
                detail=f"{name} is required and cannot be empty"
            )
    
    # Validate optional registration_number if provided
    if registration_number is not None and not registration_number.strip():
        raise HTTPException(
            status_code=400,
            detail="registration_number cannot be empty if provided"
        )
    
    # Check for maximum length
    max_lengths = [
        (spv, "spv", 100),
        (vendor, "vendor", 100),
    ]
    for field, name, max_len in max_lengths:
        if len(field) > max_len:
            raise HTTPException(
                status_code=400,
                detail=f"{name} exceeds maximum length of {max_len} characters"
            )
    
    # Check registration_number length if provided
    if registration_number and len(registration_number) > 50:
        raise HTTPException(
            status_code=400,
            detail="registration_number exceeds maximum length of 50 characters"
        )

    try:
        datetime.strptime(start_date, "%Y-%m-%d")
        datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid date format. Use YYYY-MM-DD"
        )
    
    # Validate date range
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    if end_dt < start_dt:
        raise HTTPException(
            status_code=400,
            detail="end_date must be greater than or equal to start_date"
        )

    athena = AthenaService()

    # -------------------------
    # IST → UTC → Epoch (ms)
    # -------------------------
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)


    # print("Start epoch (ms):", start_epoch_ms)
    # print("End epoch (ms):", end_epoch_ms)

    # -------------------------
    # Combined Athena Query
    # -------------------------
    # Build WHERE clause conditionally
    where_clauses = [
        f"l.spv = '{spv}'",
        f"lower(l.vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN l.gps_time < 1000000000000
                THEN l.gps_time * 1000
            ELSE l.gps_time
        END) >= {start_epoch_ms}
        """,
        f"""
        (CASE
            WHEN l.gps_time < 1000000000000
                THEN l.gps_time * 1000
            ELSE l.gps_time
        END) < {end_epoch_ms}
        """,
        "l.gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if registration_number:
        where_clauses.insert(0, f"l.registration_number = '{registration_number}'")
    
    # Add cursor condition for pagination
    if cursor:
        where_clauses.append(f"l.gps_time < {cursor}")
    
    where_clause = " AND ".join(where_clauses)
    
    combined_query = f"""
    WITH joined_data AS (
    SELECT
        l.registration_number,
        l.gps_time,
        l.event_datetime,
        l.latitude,
        l.longitude,
        l.altitude,
        l.head,
        l.speed,
        l.vendor,
        l.spv,

        -- BMS columns
        b.voltage,
        b.current,
        b.soc,
        b.soh,
        b.charge_cycles,
        b.charger_gun_detected_2,

        -- MCU column
        m.total_vehicle_distance,

        ROW_NUMBER() OVER (
            PARTITION BY l.registration_number, l.gps_time
            ORDER BY
                ABS(l.gps_time - b.gps_time),
                ABS(l.gps_time - m.gps_time)
        ) AS rn

    FROM unified.location l

    -- BMS join (nearest in time)
    LEFT JOIN unified.bms b
        ON l.registration_number = b.registration_number
       AND l.spv = b.spv
       AND lower(l.vendor) = lower(b.vendor)
       AND b.gps_time BETWEEN l.gps_time - 60000
                           AND l.gps_time + 60000

    -- MCU join (nearest in time)
    LEFT JOIN unified.mcu m
        ON l.registration_number = m.registration_number
       AND l.spv = m.spv
       AND lower(l.vendor) = lower(m.vendor)
       AND m.gps_time BETWEEN l.gps_time - 60000
                           AND l.gps_time + 60000

    WHERE {where_clause}
)

SELECT
    registration_number,
    gps_time,
    event_datetime,
    latitude,
    longitude,
    altitude,
    head,
    speed,
    vendor,
    spv,

    -- BMS
    voltage,
    current,
    soc,
    soh,
    charge_cycles,
    charger_gun_detected_2,

    -- MCU
    total_vehicle_distance

FROM joined_data
WHERE rn = 1
ORDER BY gps_time DESC
LIMIT {limit}
"""

    try:
        data = athena.execute_query(combined_query)
        
        # Get next cursor (last gps_time in results)
        next_cursor = None
        has_more = False
        if data and len(data) == limit:
            next_cursor = data[-1].get('gps_time')
            has_more = True

        return {
            "registration_number": registration_number if registration_number else "all",
            "start_date": start_date,
            "end_date": end_date,
            "count": len(data),
            "data": data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit
            }
        }

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Athena query execution failed: {str(e)}"
        )


@router.get("/location")
def get_location(
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return")
):
    """
    Get Location data for a vehicle within date range with cursor pagination
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate maximum length
    if len(registration_number) > 50:
        raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    if len(spv) > 100:
        raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # -------------------------
    # IST → UTC → Epoch (ms)
    # -------------------------
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Build WHERE clause with cursor for pagination
    where_clauses = [
        f"spv = '{spv}'",
        f"lower(vendor) = lower('{vendor}')",
        f"registration_number = '{registration_number}'",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    # Add cursor condition for pagination
    if cursor:
        where_clauses.append(f"gps_time < {cursor}")
    
    where_clause = " AND ".join(where_clauses)
    
    location_query = f"""
    SELECT {get_location_columns()}
    FROM "unified"."location"
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        location_data = athena.execute_query(location_query)
        
        # Get next cursor (last gps_time in results)
        next_cursor = None
        has_more = False
        if location_data and len(location_data) == limit:
            next_cursor = location_data[-1].get('gps_time')
            has_more = True
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(location_data),
            "data": location_data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/bms")
def get_bms(
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return")
):
    """
    Get BMS data for a vehicle within date range with cursor pagination
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate maximum length
    if len(registration_number) > 50:
        raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    if len(spv) > 100:
        raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # -------------------------
    # IST → UTC → Epoch (ms)
    # -------------------------
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Build WHERE clause with cursor for pagination
    where_clauses = [
        f"spv = '{spv}'",
        f"lower(vendor) = lower('{vendor}')",
        f"registration_number = '{registration_number}'",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    # Add cursor condition for pagination
    if cursor:
        where_clauses.append(f"gps_time < {cursor}")
    
    where_clause = " AND ".join(where_clauses)
    
    bms_query = f"""
    SELECT {get_bms_columns()}
    FROM "unified"."bms"
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        bms_data = athena.execute_query(bms_query)
        
        # Get next cursor (last gps_time in results)
        next_cursor = None
        has_more = False
        if bms_data and len(bms_data) == limit:
            next_cursor = bms_data[-1].get('gps_time')
            has_more = True
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(bms_data),
            "data": bms_data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/mcu")
def get_mcu(
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return")
):
    """
    Get MCU (Motor Control Unit) data for a vehicle within date range with cursor pagination
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate maximum length
    if len(registration_number) > 50:
        raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    if len(spv) > 100:
        raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # -------------------------
    # IST → UTC → Epoch (ms)
    # -------------------------
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Build WHERE clause with cursor for pagination
    where_clauses = [
        f"spv = '{spv}'",
        f"lower(vendor) = lower('{vendor}')",
        f"registration_number = '{registration_number}'",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    # Add cursor condition for pagination
    if cursor:
        where_clauses.append(f"gps_time < {cursor}")
    
    where_clause = " AND ".join(where_clauses)
    
    mcu_query = f"""
    SELECT {get_mcu_columns()}
    FROM "unified"."mcu"
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        mcu_data = athena.execute_query(mcu_query)
        
        # Get next cursor (last gps_time in results)
        next_cursor = None
        has_more = False
        if mcu_data and len(mcu_data) == limit:
            next_cursor = mcu_data[-1].get('gps_time')
            has_more = True
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(mcu_data),
            "data": mcu_data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/vcu")
def get_vcu(
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return")
):
    """
    Get VCU (Vehicle Control Unit) data for a vehicle within date range with cursor pagination
    """
    # Validate required parameters
    if not registration_number or not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number is required and cannot be empty")
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate maximum length
    if len(registration_number) > 50:
        raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    if len(spv) > 100:
        raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    try:
        # Validate date format
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # -------------------------
    # IST → UTC → Epoch (ms)
    # -------------------------
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Build WHERE clause with cursor for pagination
    where_clauses = [
        f"spv = '{spv}'",
        f"lower(vendor) = lower('{vendor}')",
        f"registration_number = '{registration_number}'",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    # Add cursor condition for pagination
    if cursor:
        where_clauses.append(f"gps_time < {cursor}")
    
    where_clause = " AND ".join(where_clauses)
    
    vcu_query = f"""
    SELECT {get_vcu_columns()}
    FROM "unified"."vcu"
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """
    
    try:
        vcu_data = athena.execute_query(vcu_query)
        
        # Get next cursor (last gps_time in results)
        next_cursor = None
        has_more = False
        if vcu_data and len(vcu_data) == limit:
            next_cursor = vcu_data[-1].get('gps_time')
            has_more = True
        
        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(vcu_data),
            "data": vcu_data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit
            }
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/latest-vehicle-distance")
def get_latest_vehicle_distance(
    vendor: str = Query(..., description="Vendor name (required)"),
    registration_number: str = Query(default=None, description="Vehicle registration number (optional)"),
    spv: str = Query(default=None, description="SPV name (optional)"),
    start_date: str = Query(default=None, description="Start date in format YYYY-MM-DD (optional)"),
    end_date: str = Query(default=None, description="End date in format YYYY-MM-DD (optional)")
):
    """
    Get latest record with non-null total_vehicle_distance for each unique vehicle.
    Only vendor is required, all other parameters are optional.
    Returns one latest point per vehicle where total_vehicle_distance is not null.
    """
    # Validate required parameter
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    
    # Validate maximum length
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    # Validate optional parameters if provided
    if registration_number is not None:
        if not registration_number.strip():
            raise HTTPException(status_code=400, detail="registration_number cannot be empty if provided")
        if len(registration_number) > 50:
            raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    
    if spv is not None:
        if not spv.strip():
            raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
        if len(spv) > 100:
            raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
    
    # Validate dates if provided
    start_epoch_ms = None
    end_epoch_ms = None
    
    if start_date or end_date:
        # If one date is provided, both should be provided
        if not start_date or not end_date:
            raise HTTPException(
                status_code=400, 
                detail="Both start_date and end_date must be provided together"
            )
        
        if not start_date.strip() or not end_date.strip():
            raise HTTPException(status_code=400, detail="Date values cannot be empty if provided")
        
        try:
            datetime.strptime(start_date, '%Y-%m-%d')
            datetime.strptime(end_date, '%Y-%m-%d')
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
        
        # Validate date range
        start_dt = datetime.strptime(start_date, '%Y-%m-%d')
        end_dt = datetime.strptime(end_date, '%Y-%m-%d')
        if end_dt < start_dt:
            raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
        
        # Convert to epoch
        start_epoch_ms = ist_start_to_epoch_ms(start_date)
        end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    athena = AthenaService()
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        "total_vehicle_distance IS NOT NULL",
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if registration_number:
        where_clauses.append(f"registration_number = '{registration_number}'")
    
    if spv:
        where_clauses.append(f"spv = '{spv}'")
    
    if start_epoch_ms and end_epoch_ms:
        where_clauses.append(f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """)
        where_clauses.append(f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """)
    
    where_clause = " AND ".join(where_clauses)
    
    # Query to get latest record per vehicle with non-null distance
    query = f"""
    WITH ranked_data AS (
        SELECT 
            {get_mcu_columns()},
            ROW_NUMBER() OVER (
                PARTITION BY registration_number 
                ORDER BY gps_time DESC
            ) as rn
        FROM "unified"."mcu"
        WHERE {where_clause}
    )
    SELECT 
        registration_number,
        vendor,
        spv,
        gps_time,
        event_datetime,
        total_vehicle_distance
    FROM ranked_data
    WHERE rn = 1
    ORDER BY registration_number
    """
    
    try:
        data = athena.execute_query(query)
        
        return {
            "vendor": vendor,
            "spv": spv if spv else "all",
            "registration_number": registration_number if registration_number else "all",
            "start_date": start_date if start_date else "not specified",
            "end_date": end_date if end_date else "not specified",
            "count": len(data),
            "data": data
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")
