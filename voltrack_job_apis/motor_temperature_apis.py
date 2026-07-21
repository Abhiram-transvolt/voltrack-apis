from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List, Dict, Any
from datetime import date
from botocore.exceptions import ClientError
import base64
import re
import logging
import time

from fastapi.concurrency import run_in_threadpool
from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".motor_temperature'

# ---------------------------------------------------------
# Logging Setup
# ---------------------------------------------------------
logger = logging.getLogger("motor_temperature_api")
logger.setLevel(logging.INFO)

# ---------------------------------------------------------
# Regex Validation
# ---------------------------------------------------------
REG_NUMBER_REGEX = re.compile(r"^[A-Z0-9\-]+$")
SAFE_STRING_REGEX = re.compile(r"^[A-Za-z0-9_\-]+$")
SAFE_WORD_REGEX = re.compile(r"^[A-Za-z0-9_\-\s]+$")



# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------
def validate_registration(reg: str) -> str:

    reg = reg.upper().strip()

    if not REG_NUMBER_REGEX.match(reg):

        raise HTTPException(
            status_code=400,
            detail={
                "error": "INVALID_REGISTRATION_NUMBER",
                "message": (
                    "registration_number can only contain "
                    "A-Z, 0-9 and hyphen (-)"
                )
            }
        )

    return reg


def validate_safe_string(
    value: str,
    field: str
) -> str:

    value = value.strip()

    if not SAFE_STRING_REGEX.match(value):

        raise HTTPException(
            status_code=400,
            detail={
                "error": f"INVALID_{field.upper()}",
                "message": (
                    f"{field} contains invalid characters"
                )
            }
        )

    return value


def validate_safe_word(
    value: str,
    field: str
) -> str:

    value = value.strip()

    if not SAFE_WORD_REGEX.match(value):

        raise HTTPException(
            status_code=400,
            detail={
                "error": f"INVALID_{field.upper()}",
                "message": (
                    f"{field} contains invalid characters"
                )
            }
        )

    return value


SOURCE_MAPPING = {
    "eka": ["mcu_raw_parsed"],
    "intangles": ["mcu", "mcu_raw_parsed"]
}


def get_motor_temperature_default_source(vendor: Optional[str]) -> Optional[str]:
    """
    Only auto-default when the vendor has exactly one valid source value;
    the generic cross-endpoint source mapping ("raw_parsed"/"translated")
    doesn't match this table's source vocabulary ("mcu"/"mcu_raw_parsed").
    """
    if not vendor:
        return None
    allowed = SOURCE_MAPPING.get(vendor.lower(), [])
    return allowed[0] if len(allowed) == 1 else None


def validate_vendor(vendor: str) -> str:
    vendor = validate_safe_word(vendor, "vendor").lower()
    if vendor not in SOURCE_MAPPING:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "INVALID_VENDOR",
                "message": f"vendor '{vendor}' is not supported"
            }
        )
    return vendor


def validate_source(
    vendor: Optional[str],
    source: str
) -> str:
    if not vendor:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "VENDOR_REQUIRED",
                "message": "vendor is required to validate source"
            }
        )
        
    vendor = vendor.lower()
    source = validate_safe_string(source, "source")
    
    allowed_sources = SOURCE_MAPPING.get(vendor, [])
    if source not in allowed_sources:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "INVALID_SOURCE",
                "message": (
                    f"source '{source}' is not allowed for "
                    f"vendor '{vendor}'. Allowed: {', '.join(allowed_sources)}"
                )
            }
        )
    return source


# ---------------------------------------------------------
# Date Validation
# ---------------------------------------------------------
def validate_date_range(
    start_date: Optional[date],
    end_date: Optional[date]
):

    # ---------------------------------------------------------
    # Both Dates Mandatory
    # ---------------------------------------------------------
    if start_date and not end_date:

        raise HTTPException(
            status_code=400,
            detail={
                "error": "END_DATE_REQUIRED",
                "message": (
                    "end_date is required when "
                    "start_date is provided"
                )
            }
        )

    if end_date and not start_date:

        raise HTTPException(
            status_code=400,
            detail={
                "error": "START_DATE_REQUIRED",
                "message": (
                    "start_date is required when "
                    "end_date is provided"
                )
            }
        )

    # ---------------------------------------------------------
    # Range Validation
    # ---------------------------------------------------------
    if start_date and end_date:

        if start_date > end_date:

            raise HTTPException(
                status_code=400,
                detail={
                    "error": "INVALID_DATE_RANGE",
                    "message": (
                        "start_date cannot be "
                        "greater than end_date"
                    )
                }
            )

        if (end_date - start_date).days > 90:

            raise HTTPException(
                status_code=400,
                detail={
                    "error": "DATE_RANGE_TOO_LARGE",
                    "message": (
                        "Maximum allowed date range "
                        "is 90 days"
                    )
                }
            )

        if end_date > date.today():

            raise HTTPException(
                status_code=400,
                detail={
                    "error": "INVALID_END_DATE",
                    "message": (
                        "end_date cannot be "
                        "greater than current date"
                    )
                }
            )


# ---------------------------------------------------------
# Cursor Encoding / Decoding
# ---------------------------------------------------------
def encode_cursor(
    dt: str,
    registration: str
) -> str:

    raw = f"{dt}|{registration}"

    return base64.b64encode(
        raw.encode()
    ).decode()


def decode_cursor(cursor: str):

    try:

        decoded = base64.b64decode(
            cursor
        ).decode()

        dt, reg = decoded.split("|")

        return dt, reg

    except Exception:

        raise HTTPException(
            status_code=400,
            detail={
                "error": "INVALID_CURSOR",
                "message": (
                    "Cursor is malformed or invalid"
                )
            }
        )


# ---------------------------------------------------------
# Type Casting
# ---------------------------------------------------------
FLOAT_FIELDS = {
    "max_motor_temperature",
    "motor_torque",
    "motor_power",
    "traction_motor_coolant_temperature"
}

DATE_FIELDS = {"dt"}


def cast_row_types(
    row: Dict[str, Any]
) -> Dict[str, Any]:

    new_row = {}

    for key, value in row.items():

        if value is None:
            new_row[key] = None
            continue

        try:

            if key in FLOAT_FIELDS:
                new_row[key] = float(value)

            elif key in DATE_FIELDS:
                new_row[key] = str(value)

            else:
                new_row[key] = value

        except Exception:
            new_row[key] = value

    return new_row


# ---------------------------------------------------------
# Filter Builder
# ---------------------------------------------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    source: Optional[str],
    start_date: Optional[date],
    end_date: Optional[date],
) -> List[str]:

    filters = []

    # ---------------------------------------------------------
    # Date Filters
    # ---------------------------------------------------------
    if start_date:

        filters.append(
            f"dt >= DATE '{start_date}'"
        )

    if end_date:

        filters.append(
            f"dt <= DATE '{end_date}'"
        )

    # ---------------------------------------------------------
    # registration_number
    # ---------------------------------------------------------
    if registration_number:

        registration_number = validate_registration(
            registration_number
        )

        filters.append(
            f"registration_number = "
            f"'{registration_number}'"
        )

    # ---------------------------------------------------------
    # vendor
    # ---------------------------------------------------------
    if vendor:

        vendor = validate_vendor(vendor)

        filters.append(
            f"vendor = '{vendor}'"
        )

    # ---------------------------------------------------------
    # spv
    # ---------------------------------------------------------
    if spv:

        spv = validate_safe_word(
            spv,
            "spv"
        )

        filters.append(
            f"spv = '{spv}'"
        )

    # ---------------------------------------------------------
    # source
    # ---------------------------------------------------------
    actual_source = source or get_motor_temperature_default_source(vendor)
    if actual_source:
        actual_source = validate_source(vendor, actual_source) if source else actual_source
        filters.append(f"source = '{actual_source}'")

    return filters


# ---------------------------------------------------------
# Endpoint
# ---------------------------------------------------------
@router.get("/motor-temperature")
async def get_motor_temperature(

    registration_number: Optional[str] = Query(
        None,
        min_length=3,
        max_length=25,
        description="Vehicle registration number"
    ),

    vendor: Optional[str] = Query(
        None,
        min_length=2,
        max_length=50,
        description="Vendor name"
    ),

    spv: Optional[str] = Query(
        None,
        min_length=2,
        max_length=100,
        description="SPV name"
    ),

    source: Optional[str] = Query(
        None,
        min_length=2,
        max_length=50,
        description="Data source"
    ),

    start_date: Optional[date] = Query(
        None,
        description="Start date"
    ),

    end_date: Optional[date] = Query(
        None,
        description="End date"
    ),

    cursor: Optional[str] = Query(
        None,
        min_length=5,
        description="Pagination cursor"
    ),

    limit: int = Query(
        200,
        ge=1,
        le=2000,
        description="Maximum records to return"
    ),
):

    start_time = time.time()

    try:

        # ---------------------------------------------------------
        # Validation
        # ---------------------------------------------------------
        validate_date_range(
            start_date,
            end_date
        )

        # ---------------------------------------------------------
        # Build Filters
        # ---------------------------------------------------------
        filters = build_filters(
            registration_number=registration_number,
            vendor=vendor,
            spv=spv,
            source=source,
            start_date=start_date,
            end_date=end_date
        )

        # ---------------------------------------------------------
        # Cursor Pagination
        # ---------------------------------------------------------
        cursor_filter = ""

        if cursor:

            cursor_dt, cursor_reg = decode_cursor(
                cursor
            )

            cursor_filter = f"""
            AND (
                dt < DATE '{cursor_dt}'
                OR (
                    dt = DATE '{cursor_dt}'
                    AND registration_number <
                    '{cursor_reg}'
                )
            )
            """

        where_clause = (
            "WHERE " + " AND ".join(filters)
            if filters else ""
        )

        # ---------------------------------------------------------
        # Query
        # ---------------------------------------------------------
        query = f"""
        SELECT
            registration_number,
            timestamp,
            max_motor_temperature,
            motor_torque,
            motor_power,
            source,
            traction_motor_coolant_temperature,
            dt,
            vendor,
            spv
        FROM {TABLE}
        {where_clause}
        {cursor_filter}
        ORDER BY dt DESC, registration_number DESC
        LIMIT {limit + 1}
        """

        logger.info({
            "event": "motor_temperature_query_started",
            "query": query
        })

        # ---------------------------------------------------------
        # Execute Query
        # ---------------------------------------------------------
        rows = await run_in_threadpool(
            athena.execute_query,
            query
        )

        # ---------------------------------------------------------
        # Empty Data Handling
        # ---------------------------------------------------------
        if not rows:

            duration = round(
                time.time() - start_time,
                3
            )

            logger.warning({
                "event": "motor_temperature_no_data",
                "filters": filters
            })

            return {
                "data": [],
                "pagination": {
                    "limit": limit,
                    "next_cursor": None,
                    "has_next": False
                },
                "meta": {
                    "rows_returned": 0,
                    "execution_time_sec": duration
                }
            }

        # ---------------------------------------------------------
        # Cast Row Types
        # ---------------------------------------------------------
        rows = [
            cast_row_types(row)
            for row in rows
        ]

        # ---------------------------------------------------------
        # Pagination
        # ---------------------------------------------------------
        next_cursor = None
        has_next = False

        if len(rows) > limit:

            has_next = True

            cursor_row = rows[limit - 1]

            next_cursor = encode_cursor(
                str(cursor_row["dt"]),
                cursor_row["registration_number"]
            )

            rows = rows[:limit]

        duration = round(
            time.time() - start_time,
            3
        )

        logger.info({
            "event": "motor_temperature_query_success",
            "rows_returned": len(rows),
            "has_next": has_next,
            "duration_sec": duration
        })

        # ---------------------------------------------------------
        # Success Response
        # ---------------------------------------------------------
        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next
            },
            "meta": {
                "rows_returned": len(rows),
                "execution_time_sec": duration
            }
        }

    # ---------------------------------------------------------
    # Validation Errors
    # ---------------------------------------------------------
    except HTTPException as http_error:

        logger.warning({
            "event": "motor_temperature_validation_error",
            "error": http_error.detail
        })

        raise http_error

    # ---------------------------------------------------------
    # Athena Errors
    # ---------------------------------------------------------
    except ClientError as aws_error:

        logger.error({
            "event": "motor_temperature_aws_error",
            "error": str(aws_error)
        })

        raise HTTPException(
            status_code=503,
            detail={
                "error": "ATHENA_SERVICE_ERROR",
                "message": (
                    "Athena service is unavailable"
                )
            }
        )

    # ---------------------------------------------------------
    # Generic Errors
    # ---------------------------------------------------------
    except Exception as e:

        logger.exception({
            "event": "motor_temperature_internal_error",
            "error": str(e)
        })

        raise HTTPException(
            status_code=500,
            detail={
                "error": "INTERNAL_SERVER_ERROR",
                "message": (
                    "Unexpected internal server error"
                )
            }
        )