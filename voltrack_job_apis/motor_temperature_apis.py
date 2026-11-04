from fastapi import APIRouter, Query, HTTPException, Request
from typing import Optional, List, Dict, Any
from datetime import date
from botocore.exceptions import ClientError
import base64
import re
import logging
import time

from fastapi.concurrency import run_in_threadpool
from aws_s3_service import AthenaService
from .parameter_validator import (
    validate_query_parameters,
    validate_source_regex,
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv
)
from .parameter_validator import (
    validate_registration_number as validate_registration,
    validate_spv_strict as validate_spv,
)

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
SAFE_STRING_REGEX = re.compile(r"^[A-Za-z0-9_\-]+$")
SAFE_WORD_REGEX = re.compile(r"^[A-Za-z0-9_\-\s]+$")



# ---------------------------------------------------------
# Validation Utilities
# ---------------------------------------------------------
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


def resolve_motor_temperature_source(
    vendor: Optional[str],
    spv: Optional[str],
    source: Optional[str]
) -> Optional[str]:
    """
    Resolves the source by mapping generic sources (raw_parsed, translated)
    to motor_temperature specific sources (mcu_raw_parsed, mcu).
    If no source is provided, it falls back to the uniform mappings in parameter_validator.
    """
    resolved_source = None
    if source:
        source = validate_source_regex(source)
        if source == "raw_parsed":
            resolved_source = "mcu_raw_parsed"
        elif source == "translated":
            resolved_source = "mcu"
        else:
            resolved_source = source

    # Vendor-to-allowed-source check
    if vendor and resolved_source:
        vendor_lower = vendor.lower()
        allowed_sources_for_vendor = {
            "eka": {"mcu_raw_parsed"},
            "intangles": {"mcu", "mcu_raw_parsed"},
            "propel": {"mcu"},
            "iplt": {"mcu"},
            "eim": {"mcu"}
        }
        if vendor_lower in allowed_sources_for_vendor:
            if resolved_source not in allowed_sources_for_vendor[vendor_lower]:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "INVALID_SOURCE",
                        "message": f"Source '{source}' is not valid for vendor '{vendor}'"
                    }
                )

    if resolved_source:
        return resolved_source

    options = SOURCE_MAPPING.get((vendor or "").lower(), [])
    if len(options) == 1:  # only one valid source for this vendor: safe to default
        return options[0]

    from .parameter_validator import get_default_source
    generic_source = get_default_source(vendor, spv)
    if generic_source == "raw_parsed":
        return "mcu_raw_parsed"
    elif generic_source == "translated":
        return "mcu"

    return None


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

        spv = validate_spv(spv)

        filters.append(
            f"spv = '{spv}'"
        )

    # ---------------------------------------------------------
    # source
    # ---------------------------------------------------------
    actual_source = resolve_motor_temperature_source(vendor, spv, source)
    if actual_source:
        filters.append(f"source = '{actual_source}'")

    return filters


# ---------------------------------------------------------
# Endpoint
# ---------------------------------------------------------
@router.get("/motor-temperature")
async def get_motor_temperature(
    request: Request,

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

        provided_params = {
            k: v for k, v in {
                "registration_number": registration_number,
                "vendor": vendor,
                "spv": spv,
                "source": source,
                "start_date": start_date,
                "end_date": end_date,
                "cursor": cursor,
                "limit": limit,
            }.items() if v is not None
        }
        validate_query_parameters(request, "motor-temperature", provided_params)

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

        logger.debug({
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

        logger.debug({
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