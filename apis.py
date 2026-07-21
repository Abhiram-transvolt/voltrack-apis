from typing import Optional

from fastapi import APIRouter, Query, HTTPException, Request
from aws_s3_service import AthenaService
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from fastapi import Query, HTTPException
from datetime import datetime
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms
from query_columns import get_location_columns, get_bms_columns, get_mcu_columns, get_vcu_columns
from fastapi import Query, HTTPException
from datetime import datetime, timedelta
from voltrack_job_apis.parameter_validator import validate_query_parameters
import logging
import time
logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s"
)
router = APIRouter()


from collections import defaultdict
from datetime import datetime

CUTOVER_DATE = datetime(2026, 2, 10)
DEFAULT_COLUMNS = [
    "registration_number",
    "device_id",
    "gps_time",
    "event_datetime",
    "vendor",
    "spv"
]


@router.get("/telemetry")
def get_bms_and_location(
    request: Request,
    start_date: str = Query(...),
    end_date: str = Query(...),
    spv: str = Query(...),
    vendor: str = Query(...),
    registration_number: str = Query(default=None),
    cursor: int = Query(default=None),
    limit: int = Query(default=1000)
):

    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
            "vendor": vendor,
            "registration_number": registration_number,
            "cursor": cursor,
            "limit": limit,
        }.items() if v is not None
    }
    validate_query_parameters(request, "telemetry", provided_params)

    # -------------------------
    # Validation
    # -------------------------
    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except:
        raise HTTPException(status_code=400, detail="Invalid date format")

    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="Invalid date range")

    use_vcu = end_dt >= CUTOVER_DATE
    athena = AthenaService()

    # -------------------------
    # Epoch conversion
    # -------------------------
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)

    # -------------------------
    # WHERE clause (IMPORTANT: removed CASE 🔥)
    # -------------------------
    where_clauses = [
        f"l.spv = '{spv}'",
        f"lower(l.vendor) = lower('{vendor}')",
        f"l.gps_time >= {start_epoch_ms}",
        f"l.gps_time < {end_epoch_ms}"
    ]

    if registration_number:
        where_clauses.insert(0, f"l.registration_number = '{registration_number}'")

    if cursor:
        where_clauses.append(f"l.gps_time < {cursor}")

    where_clause = " AND ".join(where_clauses)

    # -------------------------
    # STEP 1: LOCATION QUERY
    # -------------------------
    location_query = f"""
    SELECT *
    FROM unified.location l
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """

    location_data = athena.execute_query(location_query)

    if not location_data:
        return {"count": 0, "data": []}

    # -------------------------
    # Normalize gps_time (CRITICAL 🔥)
    # -------------------------
    def normalize(data):
        for row in data:
            if row.get("gps_time"):
                row["gps_time"] = int(float(row["gps_time"]))
        return data

    location_data = normalize(location_data)

    # -------------------------
    # Extract keys
    # -------------------------
    registration_numbers = list(set([r["registration_number"] for r in location_data]))
    reg_list = ",".join([f"'{r}'" for r in registration_numbers])

    gps_times = [r["gps_time"] for r in location_data]
    min_time = min(gps_times)
    max_time = max(gps_times)

    # -------------------------
    # STEP 2: BMS QUERY
    # -------------------------
    bms_query = f"""
    SELECT *
    FROM unified.bms
    WHERE registration_number IN ({reg_list})
    AND gps_time BETWEEN {min_time - 60000} AND {max_time + 60000}
    """

    bms_data = normalize(athena.execute_query(bms_query))

    # -------------------------
    # STEP 3: DISTANCE QUERY
    # -------------------------
    if use_vcu:
        distance_query = f"""
        SELECT registration_number, gps_time, vcu_odometer
        FROM unified.vcu
        WHERE registration_number IN ({reg_list})
        AND gps_time BETWEEN {min_time - 60000} AND {max_time + 60000}
        """
    else:
        distance_query = f"""
        SELECT registration_number, gps_time, total_vehicle_distance
        FROM unified.mcu
        WHERE registration_number IN ({reg_list})
        AND gps_time BETWEEN {min_time - 60000} AND {max_time + 60000}
        """

    distance_data = normalize(athena.execute_query(distance_query))

    # -------------------------
    # STEP 4: INDEXING (FAST LOOKUP)
    # -------------------------
    def build_index(data):
        index = defaultdict(list)
        for row in data:
            index[row["registration_number"]].append(row)

        # sort for faster nearest search
        for k in index:
            index[k].sort(key=lambda x: x["gps_time"])

        return index

    bms_map = build_index(bms_data)
    dist_map = build_index(distance_data)

    # -------------------------
    # STEP 5: FAST NEAREST (binary-like)
    # -------------------------
    def find_nearest(records, target):
        if not records:
            return None

        best = None
        min_diff = 60001

        for r in records:
            diff = abs(r["gps_time"] - target)
            if diff < min_diff:
                min_diff = diff
                best = r

        return best if min_diff <= 60000 else None

    # -------------------------
    # STEP 6: MERGE
    # -------------------------
    final_data = []

    for loc in location_data:
        reg = loc["registration_number"]
        gps_time = loc["gps_time"]

        bms_match = find_nearest(bms_map.get(reg, []), gps_time)
        dist_match = find_nearest(dist_map.get(reg, []), gps_time)

        merged = dict(loc)

        # merge BMS
        if bms_match:
            merged.update({
                "voltage": bms_match.get("voltage"),
                "current": bms_match.get("current"),
                "soc": bms_match.get("soc"),
                "soh": bms_match.get("soh"),
                "charger_gun_detected_2": bms_match.get("charger_gun_detected_2"),
            })
        else:
            merged.update({
                "voltage": None,
                "current": None,
                "soc": None,
                "soh": None,
                "charger_gun_detected_2": None,
            })

        # merge distance
        if dist_match:
            merged["total_vehicle_distance"] = (
                dist_match.get("vcu_odometer") if use_vcu
                else dist_match.get("total_vehicle_distance")
            )
        else:
            merged["total_vehicle_distance"] = None

        final_data.append(merged)

    # -------------------------
    # Pagination
    # -------------------------
    next_cursor = final_data[-1]["gps_time"] if len(final_data) == limit else None

    return {
        "count": len(final_data),
        "data": final_data,
        "pagination": {
            "has_more": next_cursor is not None,
            "next_cursor": next_cursor
        },
        "source": "VCU" if use_vcu else "MCU"
    }

@router.get("/location")
def get_location(
    request: Request,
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
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "registration_number": registration_number,
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "limit": limit,
        }.items() if v is not None
    }
    validate_query_parameters(request, "location", provided_params)
    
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
    request: Request,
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
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "registration_number": registration_number,
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "limit": limit,
        }.items() if v is not None
    }
    validate_query_parameters(request, "mcu", provided_params)
    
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
    request: Request,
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
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "registration_number": registration_number,
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "limit": limit,
        }.items() if v is not None
    }
    validate_query_parameters(request, "vcu", provided_params)
    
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


@router.get("/bms/updated")
def get_bms(
    registration_number: str = Query(...),
    vendor: str = Query(...),
    spv: str = Query(...),
    start_date: str = Query(...),
    end_date: str = Query(...),
    cursor: int = Query(default=None),
    limit: int = Query(default=2000),
    columns: Optional[str] = Query(default=None)  # comma-separated
):
    # start_total = time.time()
    
    if not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number required")
    if not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor required")
    if not spv.strip():
        raise HTTPException(status_code=400, detail="spv required")

    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format YYYY-MM-DD")

    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be >= start_date")

    # logger.info(f"[TIMING] Validation: {time.time() - start_validation:.4f}s")

   
    # start_buffer = time.time()

    buffer_days = 1
    start_dt_buffer = (start_dt - timedelta(days=buffer_days)).strftime("%Y-%m-%d")
    end_dt_buffer = (end_dt + timedelta(days=buffer_days)).strftime("%Y-%m-%d")

    # logger.info(f"[TIMING] Buffer calc: {time.time() - start_buffer:.4f}s")
    # start_epoch_calc = time.time()

    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)

    # logger.info(f"[TIMING] Epoch conversion: {time.time() - start_epoch_calc:.4f}s")

    # start_columns = time.time()

    if columns:
        raw_columns = columns.split(",")

        user_columns = [
            col.strip()
            for col in raw_columns
            if col.strip().replace("_", "").isalnum()
        ]

        if not user_columns:
            raise HTTPException(status_code=400, detail="Invalid columns provided")
        final_columns = list(dict.fromkeys(DEFAULT_COLUMNS + user_columns))

        select_clause = ", ".join(final_columns)
    else:
        select_clause = get_bms_columns()

    # logger.info(f"[TIMING] Column handling: {time.time() - start_columns:.4f}s")-
    # start_where = time.time()

    where_clauses = [
        f"event_datetime >= DATE '{start_dt_buffer}'",
        f"event_datetime < DATE '{end_dt_buffer}'",

        f"spv = '{spv}'",
        f"lower(vendor) = lower('{vendor}')",
        f"registration_number = '{registration_number}'",

        f"gps_time BETWEEN {start_epoch_ms} AND {end_epoch_ms}",

        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]

    if cursor:
        where_clauses.append(f"gps_time < {cursor}")

    where_clause = " AND ".join(where_clauses)

    # logger.info(f"[TIMING] WHERE build: {time.time() - start_where:.4f}s")
    # start_query = time.time()

    query = f"""
    SELECT {select_clause}
    FROM "unified"."bms"
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """

    athena = AthenaService()

    try:
        # logger.info(f"Executing query:\n{query}")
        data = athena.execute_query(query)

        # logger.info(f"[TIMING] Athena query: {time.time() - start_query:.4f}s")
        # start_pagination = time.time()

        next_cursor = None
        has_more = False

        if data and len(data) == limit:
            next_cursor = data[-1].get("gps_time")
            has_more = True

        # logger.info(f"[TIMING] Pagination: {time.time() - start_pagination:.4f}s")

        # total_time = time.time() - start_total
        # logger.info(f"[TIMING] TOTAL API time: {total_time:.4f}s")

        return {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(data),
            "data": data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit
            },
        }

    except Exception as e:
        logger.error(f"Query failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Query failed: {str(e)}")