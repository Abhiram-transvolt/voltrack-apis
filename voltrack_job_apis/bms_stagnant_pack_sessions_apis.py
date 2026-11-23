from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import base64
import logging
import time

from fastapi import APIRouter, HTTPException, Query, Request

from aws_s3_service import AthenaService
from .parameter_validator import (
    validate_query_parameters,
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_registration_number as validate_registration,
)

router = APIRouter()
athena = AthenaService()
TABLE = '"voltrack_jobs".bms_stagnant_pack_sessions'
IST = timezone(timedelta(hours=5, minutes=30))
logger = logging.getLogger("bms_stagnant_pack_sessions_api")


def yesterday_ist() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()


def validate_date_range(
    start_date: Optional[date], end_date: Optional[date]
) -> tuple:
    today_ist = datetime.now(IST).date()

    if not start_date and not end_date:
        yesterday = yesterday_ist()
        return yesterday, yesterday, True

    if not start_date or not end_date:
        raise HTTPException(
            status_code=400,
            detail="Both start_date and end_date must be provided together",
        )
    if start_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"start_date cannot be in the future (today is {today_ist})",
        )
    if end_date > today_ist:
        raise HTTPException(
            status_code=400,
            detail=f"end_date cannot be in the future (today is {today_ist})",
        )
    if start_date > end_date:
        raise HTTPException(
            status_code=400,
            detail="start_date cannot be greater than end_date",
        )

    return start_date, end_date, False


def encode_cursor(start_time: str, registration_number: str) -> str:
    return base64.b64encode(
        f"{start_time}|{registration_number}".encode()
    ).decode()


def decode_cursor(cursor: str) -> tuple:
    try:
        start_time, registration_number = base64.b64decode(cursor).decode().split("|", 1)
        start_time = datetime.fromisoformat(start_time).strftime("%Y-%m-%d %H:%M:%S.%f")
        registration_number = validate_registration(registration_number)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid cursor")

    return start_time, registration_number


def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    start_date: Optional[date],
    end_date: Optional[date],
) -> List[str]:
    filters = []
    validated_start, validated_end, use_default = validate_date_range(start_date, end_date)

    if use_default:
        filters.append(f"dt = DATE '{validated_start}'")
    else:
        filters.append(f"dt BETWEEN DATE '{validated_start}' AND DATE '{validated_end}'")

    if registration_number:
        registration_number = validate_registration(registration_number)
        filters.append(f"registration_number = '{registration_number}'")
    if vendor:
        filters.append(f"vendor = '{validate_vendor(vendor)}'")
    if spv:
        filters.append(f"spv = '{validate_spv(spv)}'")

    return filters


def convert_row_types(row: Dict[str, Any]) -> Dict[str, Any]:
    converted = row.copy()
    integer_fields = (
        "duration_seconds",
        "pack_a_readings",
        "pack_b_readings",
        "pack_c_readings",
        "stagnant_pack_duration_seconds",
    )
    float_fields = (
        "bms_soc_gain",
        "pack_a_start",
        "pack_a_end",
        "pack_a_gain",
        "pack_b_start",
        "pack_b_end",
        "pack_b_gain",
        "pack_c_start",
        "pack_c_end",
        "pack_c_gain",
        "pack_gains_range",
    )

    for field in integer_fields:
        value = converted.get(field)
        converted[field] = int(value) if value not in (None, "") else None
    for field in float_fields:
        value = converted.get(field)
        converted[field] = float(value) if value not in (None, "") else None

    for field in ("start_time", "end_time"):
        value = converted.get(field)
        if isinstance(value, datetime):
            converted[field] = value.isoformat()
        elif value is not None:
            converted[field] = datetime.fromisoformat(str(value).replace("Z", "+00:00")).isoformat()

    value = converted.get("dt")
    if isinstance(value, datetime):
        converted["dt"] = value.date().isoformat()
    elif isinstance(value, date):
        converted["dt"] = value.isoformat()
    elif value is not None:
        converted["dt"] = str(value).split(" ")[0]

    return converted


@router.get("/bms-stagnant-pack-sessions")
async def get_bms_stagnant_pack_sessions(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(200, ge=1, le=2000),
) -> Dict[str, Any]:
    started_at = time.time()
    client_host = request.client.host
    provided_params = {
        key: value
        for key, value in {
            "registration_number": registration_number,
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "cursor": cursor,
            "limit": limit,
        }.items()
        if value is not None
    }

    try:
        validate_query_parameters(request, "bms-stagnant-pack-sessions", provided_params)
        filters = build_filters(registration_number, vendor, spv, start_date, end_date)

        cursor_filter = ""
        if cursor:
            cursor_start_time, cursor_registration = decode_cursor(cursor)
            cursor_filter = f"""
            AND (
                start_time < TIMESTAMP '{cursor_start_time}'
                OR (
                    start_time = TIMESTAMP '{cursor_start_time}'
                    AND registration_number < '{cursor_registration}'
                )
            )
            """

        query = f"""
        SELECT
            registration_number,
            start_time,
            end_time,
            duration_seconds,
            bms_soc_gain,
            pack_a_start,
            pack_a_end,
            pack_a_gain,
            pack_a_readings,
            pack_b_start,
            pack_b_end,
            pack_b_gain,
            pack_b_readings,
            pack_c_start,
            pack_c_end,
            pack_c_gain,
            pack_c_readings,
            stagnant_packs,
            pack_gains_range,
            high_imbalance,
            stagnant_pack_duration_seconds,
            dt,
            vendor,
            spv
        FROM {TABLE}
        WHERE {" AND ".join(filters)}
        {cursor_filter}
        ORDER BY start_time DESC, registration_number DESC
        LIMIT {limit + 1}
        """

        rows = [convert_row_types(row) for row in athena.execute_query(query)]
        next_cursor = None
        has_next = len(rows) > limit
        if has_next:
            cursor_row = rows[limit - 1]
            next_cursor = encode_cursor(
                cursor_row["start_time"], cursor_row["registration_number"]
            )
            rows = rows[:limit]

        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next,
            },
            "metrics": {
                "execution_time_seconds": round(time.time() - started_at, 3)
            },
        }
    except HTTPException:
        raise
    except Exception as error:
        logger.error("%s - Failed to fetch BMS stagnant pack sessions: %s", client_host, error)
        raise HTTPException(status_code=500, detail="Internal server error")
