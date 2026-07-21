from fastapi import APIRouter, Query, HTTPException, Request
from datetime import datetime

from datetime import datetime, timedelta
from aws_s3_service import AthenaService
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms
from query_columns import (
	get_mcu_raw_parsed_columns,
	get_bms_raw_parsed_columns,
	get_vcu_raw_parsed_columns,
)
from voltrack_job_apis.parameter_validator import validate_query_parameters
from typing import Optional, List
router = APIRouter()

DEFAULT_COLUMNS = [
    "registration_number",
    "gps_time",
    "event_datetime",
    "vendor",
    "spv"
]

def _validate_common_params(
	registration_number: str,
	vendor: str,
	spv: str,
	start_date: str,
	end_date: str,
):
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

	if len(registration_number) > 50:
		raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
	if len(spv) > 100:
		raise HTTPException(status_code=400, detail="spv exceeds maximum length of 100 characters")
	if len(vendor) > 100:
		raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")

	try:
		datetime.strptime(start_date, "%Y-%m-%d")
		datetime.strptime(end_date, "%Y-%m-%d")
	except ValueError:
		raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

	start_dt = datetime.strptime(start_date, "%Y-%m-%d")
	end_dt = datetime.strptime(end_date, "%Y-%m-%d")
	if end_dt < start_dt:
		raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")


def _build_time_where(start_date: str, end_date: str) -> str:
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")

    
    buffer_days = 1
    start_dt_buffer = (start_dt - timedelta(days=buffer_days)).strftime("%Y-%m-%d")
    end_dt_buffer = (end_dt + timedelta(days=buffer_days)).strftime("%Y-%m-%d")


    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)

    normalized_gps = """
    (CASE
        WHEN gps_time < 1000000000000 THEN gps_time * 1000
        ELSE gps_time
    END)
    """

    return " AND ".join([
        
        f"event_datetime >= DATE '{start_dt_buffer}'",
        f"event_datetime < DATE '{end_dt_buffer}'",

      
        f"{normalized_gps} >= {start_epoch_ms}",
        f"{normalized_gps} < {end_epoch_ms}",


        f"{normalized_gps} <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ])


import time
import logging

logger = logging.getLogger(__name__)
def _execute_raw_parsed_query(
    table_name: str,
    columns: str,
    registration_number: str,
    vendor: str,
    spv: str,
    start_date: str,
    end_date: str,
    cursor: int,
    limit: int,
    endpoint_name: str = "raw_parsed",
):
    timings = {}
    t0 = time.perf_counter()

    # -------------------------
    # 🧠 Init Athena
    # -------------------------
    t_athena_init = time.perf_counter()
    athena = AthenaService()
    timings["athena_init"] = round(time.perf_counter() - t_athena_init, 4)

    # -------------------------
    # 🧠 WHERE Clause Build
    # -------------------------
    t_where = time.perf_counter()

    base_where_clauses = [
        _build_time_where(start_date, end_date),
        f"spv = '{spv}'",
        f"lower(vendor) = lower('{vendor}')",
        f"registration_number = '{registration_number}'",
    ]

    where_clauses = list(base_where_clauses)
    if cursor:
        where_clauses.append(f"gps_time < {cursor}")

    where_clause = " AND ".join(where_clauses)
    count_where_clause = " AND ".join(base_where_clauses)

    timings["where_build"] = round(time.perf_counter() - t_where, 4)

    
    t_query_build = time.perf_counter()

    query = f"""
    SELECT {columns}
    FROM "unified"."{table_name}"
    WHERE {where_clause}
    ORDER BY gps_time DESC
    LIMIT {limit}
    """

    timings["query_build"] = round(time.perf_counter() - t_query_build, 4)


    # -------------------------
    # ⚡ Data Query Execution
    # -------------------------
    t_query_exec = time.perf_counter()

    data = athena.execute_query(query)

    timings["data_query_execution"] = round(time.perf_counter() - t_query_exec, 4)

    t_pagination = time.perf_counter()

    next_cursor = None
    has_more = False

    if data and len(data) == limit:
        next_cursor = data[-1].get("gps_time")
        has_more = True

    timings["pagination"] = round(time.perf_counter() - t_pagination, 4)


    timings["total_time"] = round(time.perf_counter() - t0, 4)

    logger.info(f"[{endpoint_name.upper()}_TIMINGS] {timings}")

    return data, next_cursor, has_more, timings

@router.get("/mcu-raw-parsed")
def get_mcu_raw_parsed(
    request: Request,
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return"),
    columns: Optional[str] = Query(default=None)  # comma-separated
):
    """
    Get MCU raw parsed data for a vehicle within date range with cursor pagination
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
            "columns": columns,
        }.items() if v is not None
    }
    validate_query_parameters(request, "mcu", provided_params)
    
    api_start = time.perf_counter()
    validation_start = time.perf_counter()
    _validate_common_params(registration_number, vendor, spv, start_date, end_date)
    validation_time = round(time.perf_counter() - validation_start, 4)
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
        select_clause = get_mcu_raw_parsed_columns()

    try:
        query_start = time.perf_counter()
        data, next_cursor, has_more, query_timings = _execute_raw_parsed_query(
            table_name="mcu_raw_parsed",
            columns=select_clause,
            registration_number=registration_number,
            vendor=vendor,
            spv=spv,
            start_date=start_date,
            end_date=end_date,
            cursor=cursor,
            limit=limit,
            endpoint_name="mcu_raw_parsed",
        )
        query_time = round(time.perf_counter() - query_start, 4)

        response_build_start = time.perf_counter()
        response = {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(data),
            "data": data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit,
            },
        }
        response_build_time = round(time.perf_counter() - response_build_start, 4)
        total_api_time = round(time.perf_counter() - api_start, 4)

        logger.info(
            f"[MCU_RAW_PARSED_API_TIMINGS] validation={validation_time}s, "
            f"query_call={query_time}s, response_build={response_build_time}s, total_api={total_api_time}s, "
            f"query_steps={query_timings}"
        )

        return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")




@router.get("/bms-raw-parsed")
def get_bms_raw_parsed(
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination"),
    limit: int = Query(default=5000, description="Max records to return"),
    columns: Optional[str] = Query(default=None)  # comma-separated
):
    """
    Optimized BMS raw parsed API
    """

    api_start = time.perf_counter()
    validation_start = time.perf_counter()
    _validate_common_params(registration_number, vendor, spv, start_date, end_date)
    validation_time = round(time.perf_counter() - validation_start, 4)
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
        select_clause = get_bms_raw_parsed_columns()

    try:
        query_start = time.perf_counter()
        data, next_cursor, has_more, query_timings = _execute_raw_parsed_query(
            table_name="bms_raw_parsed",
            columns=select_clause,
            registration_number=registration_number,
            vendor=vendor,
            spv=spv,
            start_date=start_date,
            end_date=end_date,
            cursor=cursor,
            limit=limit,
            endpoint_name="bms_raw_parsed",
        )
        query_time = round(time.perf_counter() - query_start, 4)

        response_build_start = time.perf_counter()
        response = {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(data),
            "data": data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit,
            },
        }
        response_build_time = round(time.perf_counter() - response_build_start, 4)
        total_api_time = round(time.perf_counter() - api_start, 4)

        logger.info(
            f"[BMS_RAW_PARSED_API_TIMINGS] validation={validation_time}s, "
            f"query_call={query_time}s, response_build={response_build_time}s, total_api={total_api_time}s, "
            f"query_steps={query_timings}"
        )

        return response

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Query execution failed: {str(e)}"
        )

@router.get("/vcu-raw-parsed")
def get_vcu_raw_parsed(
    registration_number: str = Query(..., description="Vehicle registration number"),
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
    limit: int = Query(default=5000, description="Max records to return"),
    columns: Optional[str] = Query(default=None)  # comma-separated
):
    """
    Get VCU raw parsed data for a vehicle within date range with cursor pagination
    """
    api_start = time.perf_counter()
    validation_start = time.perf_counter()
    _validate_common_params(registration_number, vendor, spv, start_date, end_date)
    validation_time = round(time.perf_counter() - validation_start, 4)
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
        select_clause = get_vcu_raw_parsed_columns()

    try:
        query_start = time.perf_counter()
        data, next_cursor, has_more, query_timings = _execute_raw_parsed_query(
            table_name="vcu_raw_parsed",
            columns=select_clause,
            registration_number=registration_number,
            vendor=vendor,
            spv=spv,
            start_date=start_date,
            end_date=end_date,
            cursor=cursor,
            limit=limit,
            endpoint_name="vcu_raw_parsed",
        )
        query_time = round(time.perf_counter() - query_start, 4)

        response_build_start = time.perf_counter()
        response = {
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(data),
          
            "data": data,
            "pagination": {
                "has_more": has_more,
                "next_cursor": next_cursor,
                "limit": limit,
            },
        }
        response_build_time = round(time.perf_counter() - response_build_start, 4)
        total_api_time = round(time.perf_counter() - api_start, 4)

        logger.info(
            f"[VCU_RAW_PARSED_API_TIMINGS] validation={validation_time}s, "
            f"query_call={query_time}s, response_build={response_build_time}s, total_api={total_api_time}s, "
            f"query_steps={query_timings}"
        )

        return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")
