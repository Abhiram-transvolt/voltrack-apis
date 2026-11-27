from fastapi import APIRouter, Query, HTTPException, Request
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import time
import logging

from aws_s3_service import AthenaService
from voltrack_job_apis.parameter_validator import (
    validate_query_parameters,
    get_default_source,
    validate_source_regex,
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_registration_number as validate_registration,
    REGISTRATION_NUMBER_REGEX,
)

router = APIRouter()
athena = AthenaService()
TABLE = '"voltrack_jobs".pack_voltage_differential'

# ----------------------
# Timezone
# ----------------------
IST = timezone(timedelta(hours=5, minutes=30))

# ----------------------
# Logging
# ----------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("pack_voltage_differential_api")

# ----------------------
# Validation
# ----------------------
def validate_status(status: Optional[str]) -> Optional[str]:
    """Normalize status name."""
    if status is None:
        return None
    status = status.upper()
    if not re.match(r"^[A-Z0-9_\-]+$", status):
        raise HTTPException(status_code=400, detail="Invalid status format")
    return status


# ----------------------
# Date Utilities
# ----------------------
def yesterday_ist() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()


def validate_date_range(start_date: Optional[date], end_date: Optional[date]) -> tuple:
    """
    Validate start and end dates with strict checking.
    Returns: (start_date, end_date, use_default)

    Rules:
    - Both dates must be provided together or neither
    - Neither date can be in the future
    - start_date cannot be greater than end_date
    - If neither provided, defaults to yesterday
    """
    today_ist = datetime.now(IST).date()

    if not start_date and not end_date:
        y = yesterday_ist()
        return y, y, True

    if not start_date or not end_date:
        raise HTTPException(
            status_code=400,
            detail="Both start_date and end_date must be provided together"
        )

    if start_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"start_date cannot be in the future (today is {today_ist})"
        )

    if end_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"end_date cannot be in the future (today is {today_ist})"
        )

    if start_date > end_date:
        raise HTTPException(
            status_code=400,
            detail="start_date cannot be greater than end_date"
        )

    return start_date, end_date, False


# ----------------------
# Cursor Helpers
# ----------------------
def encode_cursor(dt: str, registration: str) -> str:
    raw = f"{dt}|{registration}"
    return base64.b64encode(raw.encode()).decode()

def decode_cursor(cursor: str):
    try:
        decoded = base64.b64decode(cursor).decode()
        dt, reg = decoded.split("|")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")

    if not re.match(r"^\d{4}-\d{2}-\d{2}$", dt):
        raise HTTPException(status_code=400, detail="Invalid cursor date format")
        
    reg = reg.upper()
    if not REGISTRATION_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid cursor registration format")

    return dt, reg

# ----------------------
# Filter Builder
# ----------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    status: Optional[str],
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> List[str]:
    filters = []

    validated_start, validated_end, use_default = validate_date_range(start_date, end_date)
    if use_default:
        filters.append(f"dt = DATE '{validated_start}'")
    else:
        filters.append(f"dt BETWEEN DATE '{validated_start}' AND DATE '{validated_end}'")

    if registration_number:
        # Full-length exact match only -- see validate_registration_number()
        # for why partial values are rejected instead of prefix-matched.
        reg_val = validate_registration(registration_number)
        filters.append(f"registration_number = '{reg_val}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")
    if status:
        filters.append(f"status = '{validate_status(status)}'")

    return filters

# ----------------------
# Type Conversion
# ----------------------
def convert_row_types(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    Converts numeric fields to float and timestamp fields to ISO strings.
    Keeps 'dt' as YYYY-MM-DD string.
    """
    new_row = row.copy()

    numeric_fields = [
        "pack_a_voltage", "pack_b_voltage", "pack_c_voltage",
        "max_voltage", "min_voltage", "voltage_pack_diff",
        "imbalance_longest_session_min"
    ]

    timestamp_fields = [
        "diff_time",
        "imbalance_longest_session_start",
        "imbalance_longest_session_end",
    ]

    for f in numeric_fields:
        if f in new_row and new_row[f] is not None:
            try:
                new_row[f] = float(new_row[f])
            except (ValueError, TypeError):
                pass

    for f in timestamp_fields:
        if f in new_row and new_row[f]:
            try:
                if isinstance(new_row[f], str):
                    dt_str = new_row[f].split(".")[0]  # remove trailing .000
                    new_row[f] = datetime.fromisoformat(dt_str).isoformat()
                elif isinstance(new_row[f], datetime):
                    new_row[f] = new_row[f].isoformat()
            except Exception:
                pass

    # Keep 'dt' as YYYY-MM-DD string
    if "dt" in new_row and new_row["dt"]:
        if isinstance(new_row["dt"], datetime):
            new_row["dt"] = new_row["dt"].date().isoformat()
        else:
            new_row["dt"] = str(new_row["dt"]).split(" ")[0]

    return new_row

# ----------------------
# Voltage Differential Endpoint
# ----------------------
@router.get("/pack-voltage-imbalance")
async def get_pack_voltage_imbalance(
    request: Request,
    registration_number: Optional[str] = Query(None, description="Filter by registration number prefix (case-insensitive)"),
    vendor: Optional[str] = Query(None, description="Filter by vendor (case-insensitive)"),
    spv: Optional[str] = Query(None, description="Filter by SPV/service provider vehicle (case-insensitive)"),
    status: Optional[str] = Query(None, description="Filter by status (case-insensitive)"),
    start_date: Optional[date] = Query(None, description="Start date in format YYYY-MM-DD (defaults to yesterday if omitted)"),
    end_date: Optional[date] = Query(None, description="End date in format YYYY-MM-DD (defaults to yesterday if omitted)"),
    cursor: Optional[str] = Query(None, description="Pagination cursor from previous response (base64-encoded)"),
    source: Optional[str] = Query(None, description="Filter by source"),
    limit: int = Query(500, ge=1, le=2000, description="Items per page (max 2000)"),
) -> Dict[str, Any]:

    start_api = time.time()
    logger.debug(f"Request /pack-voltage-imbalance from {request.client.host}")

    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "registration_number": registration_number,
            "vendor": vendor,
            "spv": spv,
            "status": status,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "source": source,
            "limit": limit,
        }.items() if v is not None
    }
    validate_query_parameters(request, "pack-voltage-differential", provided_params)
    # Ordering + mandatory-pairing + no-future-dates already enforced
    # above via validate_date_range() at the top of this function.

    filters = build_filters(registration_number, vendor, spv, status, start_date, end_date)
    effective_source = source or get_default_source(vendor, spv)
    if effective_source:
        effective_source = validate_source_regex(effective_source)
        filters.append(f"source = '{effective_source}'")


    cursor_filter = ""
    if cursor:
        cursor_dt, cursor_reg = decode_cursor(cursor)
        # Using string comparison for dt since date prefix might not be used here if it's stored as string or date type. 
        # But assuming dt is DATE type like in other tables.
        cursor_filter_clause = f"""
        (
            dt < DATE '{cursor_dt}'
            OR (
                dt = DATE '{cursor_dt}'
                AND registration_number < '{cursor_reg}'
            )
        )
        """
        if filters:
            cursor_filter = f" AND {cursor_filter_clause}"
        else:
            cursor_filter = f" {cursor_filter_clause}"
            # Need to prepend WHERE later if filters is empty

    where_clause = ""
    if filters:
        where_clause = "WHERE " + " AND ".join(filters) + cursor_filter
    elif cursor:
        where_clause = "WHERE " + cursor_filter

    query = f"""
    SELECT
        registration_number,
        max_imbalance_pack,
        diff_time,
        pack_a_voltage,
        pack_b_voltage,
        pack_c_voltage,
        max_voltage,
        min_voltage,
        voltage_pack_diff,
        status,
        source,
        imbalance_longest_session_min,
        imbalance_longest_session_start,
        imbalance_longest_session_end,
        imbalance_longest_session_status,
        dt,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    ORDER BY dt DESC, registration_number DESC
    LIMIT {limit + 1}
    """

    try:
        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit - 1]
            next_cursor = encode_cursor(str(cursor_row["dt"]), cursor_row["registration_number"])
            rows = rows[:limit]

        rows = [convert_row_types(r) for r in rows]

        duration_api = round(time.time() - start_api, 3)
        return {
            "data": rows,
            "pagination": {"limit": limit, "next_cursor": next_cursor, "has_next": has_next},
            "metrics": {"execution_time_seconds": duration_api}
        }

    except Exception as e:
        logger.error(f"Error in /pack-voltage-differential: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
