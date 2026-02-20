from fastapi import APIRouter, Query, HTTPException
from datetime import datetime

from aws_s3_service import AthenaService
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms
from query_columns import (
	get_mcu_raw_parsed_columns,
	get_bms_raw_parsed_columns,
	get_vcu_raw_parsed_columns,
)

router = APIRouter()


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
	start_epoch_ms = ist_start_to_epoch_ms(start_date)
	end_epoch_ms = ist_end_to_epoch_ms(end_date)

	return " AND ".join(
		[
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
			"gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)",
		]
	)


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
):
	athena = AthenaService()

	where_clauses = [
		f"spv = '{spv}'",
		f"lower(vendor) = lower('{vendor}')",
		f"registration_number = '{registration_number}'",
		_build_time_where(start_date, end_date),
	]

	if cursor:
		where_clauses.append(f"gps_time < {cursor}")

	where_clause = " AND ".join(where_clauses)

	query = f"""
	SELECT {columns}
	FROM "unified"."{table_name}"
	WHERE {where_clause}
	ORDER BY gps_time DESC
	LIMIT {limit}
	"""

	data = athena.execute_query(query)

	next_cursor = None
	has_more = False
	if data and len(data) == limit:
		next_cursor = data[-1].get("gps_time")
		has_more = True

	return data, next_cursor, has_more


@router.get("/mcu-raw-parsed")
def get_mcu_raw_parsed(
	registration_number: str = Query(..., description="Vehicle registration number"),
	vendor: str = Query(..., description="Vendor name"),
	spv: str = Query(..., description="SPV name"),
	start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
	end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
	cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
	limit: int = Query(default=5000, description="Max records to return"),
):
	"""
	Get MCU raw parsed data for a vehicle within date range with cursor pagination
	"""
	_validate_common_params(registration_number, vendor, spv, start_date, end_date)

	try:
		data, next_cursor, has_more = _execute_raw_parsed_query(
			table_name="mcu_raw_parsed",
			columns=get_mcu_raw_parsed_columns(),
			registration_number=registration_number,
			vendor=vendor,
			spv=spv,
			start_date=start_date,
			end_date=end_date,
			cursor=cursor,
			limit=limit,
		)

		return {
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
	except Exception as e:
		raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/bms-raw-parsed")
def get_bms_raw_parsed(
	registration_number: str = Query(..., description="Vehicle registration number"),
	vendor: str = Query(..., description="Vendor name"),
	spv: str = Query(..., description="SPV name"),
	start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
	end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
	cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
	limit: int = Query(default=5000, description="Max records to return"),
):
	"""
	Get BMS raw parsed data for a vehicle within date range with cursor pagination
	"""
	_validate_common_params(registration_number, vendor, spv, start_date, end_date)

	try:
		data, next_cursor, has_more = _execute_raw_parsed_query(
			table_name="bms_raw_parsed",
			columns=get_bms_raw_parsed_columns(),
			registration_number=registration_number,
			vendor=vendor,
			spv=spv,
			start_date=start_date,
			end_date=end_date,
			cursor=cursor,
			limit=limit,
		)

		return {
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
	except Exception as e:
		raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")


@router.get("/vcu-raw-parsed")
def get_vcu_raw_parsed(
	registration_number: str = Query(..., description="Vehicle registration number"),
	vendor: str = Query(..., description="Vendor name"),
	spv: str = Query(..., description="SPV name"),
	start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
	end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
	cursor: int = Query(default=None, description="Cursor for pagination (last gps_time from previous response)"),
	limit: int = Query(default=5000, description="Max records to return"),
):
	"""
	Get VCU raw parsed data for a vehicle within date range with cursor pagination
	"""
	_validate_common_params(registration_number, vendor, spv, start_date, end_date)

	try:
		data, next_cursor, has_more = _execute_raw_parsed_query(
			table_name="vcu_raw_parsed",
			columns=get_vcu_raw_parsed_columns(),
			registration_number=registration_number,
			vendor=vendor,
			spv=spv,
			start_date=start_date,
			end_date=end_date,
			cursor=cursor,
			limit=limit,
		)

		return {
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
	except Exception as e:
		raise HTTPException(status_code=500, detail=f"Query execution failed: {str(e)}")
