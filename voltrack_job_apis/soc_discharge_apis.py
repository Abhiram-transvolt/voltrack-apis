from fastapi import APIRouter, Query, HTTPException
from typing import Optional, List
from datetime import datetime, timedelta, timezone, date
import base64

from aws_s3_service import AthenaService

router = APIRouter()
athena = AthenaService()

TABLE = '"voltrack_jobs".soc_discharge'

IST = timezone(timedelta(hours=5, minutes=30))


# ---------------------------------------------------------
# Utilities
# ---------------------------------------------------------
def sanitize(value: str) -> str:
    return value.replace("'", "")


def default_date() -> date:
    return (datetime.now(IST) - timedelta(days=1)).date()


# ---------------------------------------------------------
# Cursor Helpers (same as reference)
# ---------------------------------------------------------
def encode_cursor(start_time: str, registration: str) -> str:
    raw = f"{start_time}|{registration}"
    return base64.b64encode(raw.encode()).decode()


def decode_cursor(cursor: str):
    try:
        decoded = base64.b64decode(cursor).decode()
        start_time, reg = decoded.split("|")
        return start_time, reg
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor")


# ---------------------------------------------------------
# Filter Builder
# ---------------------------------------------------------
def build_filters(
    registration_number: Optional[str],
    vendor: Optional[str],
    spv: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
) -> List[str]:

    filters = []

    # Default partition filter
    if not start_date and not end_date:
        filters.append(f"dt = DATE '{default_date()}'")
    else:
        if start_date:
            filters.append(f"dt >= DATE '{start_date}'")
        if end_date:
            filters.append(f"dt <= DATE '{end_date}'")

    if registration_number:
        filters.append(f"registration_number = '{sanitize(registration_number)}'")
    if vendor:
        filters.append(f"vendor = '{sanitize(vendor)}'")
    if spv:
        filters.append(f"spv = '{sanitize(spv)}'")

    return filters


# ==========================================================
# GET SOC DISCHARGE WITH CORRECT PAGINATION
# ==========================================================
@router.get("/soc-discharge")
def get_soc_discharge(
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    cursor: Optional[str] = Query(None, description="Pagination cursor"),
    limit: int = Query(200, le=2000),
):
    filters = build_filters(registration_number, vendor, spv, start_date, end_date)

    # ---------------------------------------------------------
    # Cursor Filter (Athena-safe)
    # ---------------------------------------------------------
    cursor_filter = ""
    if cursor:
        cursor_start_time, cursor_reg = decode_cursor(cursor)

        cursor_filter = f"""
        AND (
            start_time_ist < TIMESTAMP '{cursor_start_time}'
            OR (
                start_time_ist = TIMESTAMP '{cursor_start_time}'
                AND registration_number < '{sanitize(cursor_reg)}'
            )
        )
        """

    where_clause = ""
    if filters:
        where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        dt,
        total_discharge_pct,
        first_soc,
        last_soc,
        avg_soc,
        distance_km,
        distance_source,
        energy_consumed_kwh,
        efficiency_kwh_per_km,
        soc_efficiency_pct_per_km,
        start_time_ist,
        end_time_ist,
        battery_capacity_kwh,
        vendor,
        spv,
        source
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY start_time_ist DESC, registration_number DESC
    LIMIT {limit + 1}
    """

    try:
        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        # ---------------------------------------------------------
        # Correct pagination logic
        # ---------------------------------------------------------
        if len(rows) > limit:
            has_next = True

            cursor_row = rows[limit]  # ✅ correct row

            next_cursor = encode_cursor(
                str(cursor_row["start_time_ist"]),
                cursor_row["registration_number"],
            )

            rows = rows[:limit]

        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next,
            },
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# VEHICLE EFFICIENCY TREND
# ==========================================================
@router.get("/soc-discharge/efficiency-trend")
def efficiency_trend(
    registration_number: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    filters = [f"registration_number = '{sanitize(registration_number)}'"]

    if start_date:
        filters.append(f"dt >= DATE '{start_date}'")
    if end_date:
        filters.append(f"dt <= DATE '{end_date}'")

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        dt,
        efficiency_kwh_per_km,
        soc_efficiency_pct_per_km,
        distance_km,
        source
    FROM {TABLE}
    {where_clause}
    ORDER BY dt
    """

    try:
        results = athena.execute_query(query)
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# FLEET EFFICIENCY
# ==========================================================
@router.get("/soc-discharge/fleet-efficiency")
def fleet_efficiency():
    query = f"""
    SELECT
        vendor,
        AVG(efficiency_kwh_per_km) AS avg_efficiency,
        AVG(distance_km) AS avg_distance,
        AVG(energy_consumed_kwh) AS avg_energy
    FROM {TABLE}
    GROUP BY vendor
    """

    try:
        results = athena.execute_query(query)
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==========================================================
# VEHICLE SUMMARY (FIXED PAGINATION)
# ==========================================================
@router.get("/soc-discharge/vehicle-summary")
def vehicle_summary(
    registration_number: str,
    cursor: Optional[str] = Query(None),
    limit: int = Query(200, le=2000),
):
    filters = [f"registration_number = '{sanitize(registration_number)}'"]

    cursor_filter = ""
    if cursor:
        cursor_dt = base64.b64decode(cursor).decode()

        cursor_filter = f"""
        AND dt < DATE '{cursor_dt}'
        """

    where_clause = "WHERE " + " AND ".join(filters)

    query = f"""
    SELECT
        registration_number,
        dt,
        total_discharge_pct,
        distance_km,
        energy_consumed_kwh,
        efficiency_kwh_per_km,
        soc_efficiency_pct_per_km,
        start_time_ist,
        end_time_ist,
        source,
        vendor,
        spv
    FROM {TABLE}
    {where_clause}
    {cursor_filter}
    ORDER BY dt DESC
    LIMIT {limit + 1}
    """

    try:
        rows = athena.execute_query(query)

        next_cursor = None
        has_next = False

        if len(rows) > limit:
            has_next = True
            cursor_row = rows[limit]

            next_cursor = base64.b64encode(
                str(cursor_row["dt"]).encode()
            ).decode()

            rows = rows[:limit]

        return {
            "data": rows,
            "pagination": {
                "limit": limit,
                "next_cursor": next_cursor,
                "has_next": has_next,
            },
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))