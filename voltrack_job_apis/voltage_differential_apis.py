from fastapi import APIRouter, Query, HTTPException, Request
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta, timezone, date
import base64
import re
import time
import logging

from aws_s3_service import AthenaService
from .parameter_validator import validate_query_parameters

router = APIRouter()
athena = AthenaService()
TABLE = '"voltrack_jobs".voltage_differential'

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
logger = logging.getLogger("voltage_differential_api")

# ----------------------
# Validation
# ----------------------
REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")

def validate_registration(reg: str) -> str:
    reg = reg.upper()
    if not REG_NUMBER_REGEX.match(reg):
        raise HTTPException(status_code=400, detail="Invalid registration_number")
    return reg

def validate_vendor(vendor: Optional[str]) -> Optional[str]:
    """Normalize vendor name to uppercase. Accepts both lower and upper case."""
    if vendor is None:
        return None
    return vendor.lower()

def validate_spv(spv: Optional[str]) -> Optional[str]:
    """Normalize SPV name to uppercase. Accepts both lower and upper case."""
    if spv is None:
        return None
    return spv.upper()

# ---------------------------------------------------------
# Vendor Mapping
# ---------------------------------------------------------
SPV_VENDOR_MAPPING = {
    "intangles": [
        "ULTRATECH",
        "UMT",
        "MBMT",
        "VECV"
    ],
    "eka": [
        "NAGPUR"
    ],
    "propel": [
        "STAR_CEMENT"
    ]
}

# Create reverse mapping from SPV to vendor (case-insensitive)
SPV_TO_VENDOR = {}
for vendor, spvs in SPV_VENDOR_MAPPING.items():
    for spv in spvs:
        SPV_TO_VENDOR[spv.lower()] = vendor


# ---------------------------------------------------------
# Source Default Mapping
# ---------------------------------------------------------
SOURCE_DEFAULTS = {
    "eka": "raw_parsed",
    "intangles": "translated",
    "propel": "raw_parsed"
}

def get_default_source(vendor: Optional[str], spv: Optional[str]) -> Optional[str]:
    """Get default source based on SPV or vendor. Returns None if neither is specified.
    SPV takes precedence over vendor if both are provided."""
    
    # If SPV is specified, find its vendor and use that vendor's default source
    if spv:
        spv_normalized = spv.lower()
        if spv_normalized in SPV_TO_VENDOR:
            vendor_from_spv = SPV_TO_VENDOR[spv_normalized]
            return SOURCE_DEFAULTS.get(vendor_from_spv)
    
    # If vendor is specified, use vendor's default source
    if vendor:
        vendor_normalized = vendor.lower()
        return SOURCE_DEFAULTS.get(vendor_normalized)
    
    return None

# ----------------------
# Date Utility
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
    
    # Case 1: No dates → default yesterday
    if not start_date and not end_date:
        y = yesterday_ist()
        return y, y, True

    # Case 2: Only one provided → reject
    if not start_date or not end_date:
        raise HTTPException(
            status_code=400,
            detail="Both start_date and end_date must be provided together"
        )

    # Case 3: start_date is in the future
    if start_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"start_date cannot be in the future (today is {today_ist})"
        )

    # Case 4: end_date is in the future
    if end_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"end_date cannot be in the future (today is {today_ist})"
        )

    # Case 5: Invalid range
    if start_date > end_date:
        raise HTTPException(
            status_code=400,
            detail="start_date cannot be greater than end_date"
        )

    # Case 6: Valid range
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
        return dt, reg
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")

# ----------------------
# Filter Builder
# ----------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    start_date: Optional[date],
    end_date: Optional[date],
) -> List[str]:
    filters = []
    
    # Validate dates with strict checking
    validated_start, validated_end, use_default = validate_date_range(start_date, end_date)
    
    if use_default:
        filters.append(f"dt = DATE '{validated_start}'")
    else:
        filters.append(f"dt BETWEEN DATE '{validated_start}' AND DATE '{validated_end}'")
    
    if registration_number:
        filters.append(f"registration_number = '{validate_registration(registration_number)}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")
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
        "pack_a_max_cell_volt", "pack_a_min_cell_volt", "pack_a_diff",
        "pack_b_max_cell_volt", "pack_b_min_cell_volt", "pack_b_diff",
        "pack_c_max_cell_volt", "pack_c_min_cell_volt", "pack_c_diff",
        "high_diff_count"
    ]

    timestamp_fields = ["pack_a_diff_time", "pack_b_diff_time", "pack_c_diff_time"]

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
@router.get("/voltage-differential")
async def get_voltage_differential(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
) -> Dict[str, Any]:

    start_api = time.time()
    logger.info(f"Request /voltage-differential from {request.client.host}")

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
    validate_query_parameters(request, "voltage-differential", provided_params)

    filters = build_filters(registration_number, vendor, spv, start_date, end_date)

    cursor_filter = ""
    if cursor:
        cursor_dt, cursor_reg = decode_cursor(cursor)
        cursor_filter = f"""
        AND (
            dt < DATE '{cursor_dt}'
            OR (
                dt = DATE '{cursor_dt}'
                AND registration_number < '{cursor_reg}'
            )
        )
        """

    where_clause = "WHERE " + " AND ".join(filters) if filters else ""

    query = f"""
    SELECT
        registration_number,

        max_imbalance_pack,

        diff_time,

        pack_a_max_cell_volt,

        pack_a_min_cell_volt,

        pack_a_diff,

        pack_b_max_cell_volt,

        pack_b_min_cell_volt,

        pack_b_diff,

        pack_c_max_cell_volt,

        pack_c_min_cell_volt,

        pack_c_diff,

        high_diff_count,

        high_diff_duration_min,

        source,     



        dt,

        vendor,

        spv

    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY dt DESC, registration_number DESC
    LIMIT {limit + 1}
    """

    try:
        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]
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
        logger.error(f"Error in /voltage-differential: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))