from fastapi import APIRouter, Depends, Query, HTTPException, Request
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import Optional
import logging
import re
import time

from api_auth_service import get_db
from .parameter_validator import validate_registration_number, validate_spv_strict

router = APIRouter()

logger = logging.getLogger("vehicle_master_api")
logger.setLevel(logging.INFO)


# ---------------------------------------------------------
# CLEAN FUNCTION (FIXED)
# ---------------------------------------------------------
def clean(value):
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


# ---------------------------------------------------------
# vehicle_type
# ---------------------------------------------------------
# Fixed set of valid vehicle types. Must match one of these in full -- no
# partial/substring matching. "AC" used to be matched with ILIKE, which
# also matches "Non AC" (since "AC" is a substring of it), so filtering by
# either value silently returned both.
VALID_VEHICLE_TYPES = {"AC", "NON AC"}


def validate_vehicle_type(value: Optional[str]) -> Optional[str]:
    """Normalize (collapsing -/_/whitespace to a single space, uppercased)
    and validate against VALID_VEHICLE_TYPES. Raises 400 on anything else."""
    if value is None:
        return None
    normalized = re.sub(r"[-_\s]+", " ", value.strip()).upper()
    if normalized not in VALID_VEHICLE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid vehicle_type '{value}'. Must be one of: AC, Non AC.",
        )
    return normalized


# ---------------------------------------------------------
# Filter Builder (SAFE)
# ---------------------------------------------------------
def build_filters(
    registration_number,
    vendor,
    model_number,
    category,
    spv,
    company_name,
    depot
):
    filters = []
    params = {}

    if registration_number:
        filters.append("v.registration_number = :registration_number")
        params["registration_number"] = validate_registration_number(registration_number)

    if vendor:
        filters.append("vd.vendor_name ILIKE :vendor")
        params["vendor"] = f"%{vendor}%"

    if model_number:
        filters.append("mt.model_number ILIKE :model_number")
        params["model_number"] = f"%{model_number}%"

    if category:
        filters.append("mt.category = :category")
        params["category"] = category

    if spv:
        filters.append("v.project_name = :spv")
        params["spv"] = validate_spv_strict(spv)

    if company_name:
        filters.append("v.company_name ILIKE :company_name")
        params["company_name"] = f"%{company_name}%"

    if depot:
        filters.append("v.depot ILIKE :depot")
        params["depot"] = f"%{depot}%"

    return filters, params


# ---------------------------------------------------------
# FULL DETAILS ENDPOINT
# ---------------------------------------------------------
@router.get("/vehicle-master/full-details")
def get_vehicle_master(
    request: Request,
    registration_number: Optional[str] = Query(None),
    vendor: Optional[str] = Query(None, min_length=2, max_length=50),
    model_number: Optional[str] = Query(None, min_length=2, max_length=50),
    category: Optional[str] = Query(None, min_length=2, max_length=50),
    spv: Optional[str] = Query(None),
    company_name: Optional[str] = Query(None, min_length=2, max_length=100),
    depot: Optional[str] = Query(None, min_length=2, max_length=50),
    limit: int = Query(1000, le=10000),
    db: Session = Depends(get_db),
):
    start_time = time.time()

    try:
        filters, params = build_filters(
            registration_number,
            vendor,
            model_number,
            category,
            spv,
            company_name,
            depot
        )

        where_clause = ""
        if filters:
            where_clause = "WHERE " + " AND ".join(filters)

        query = text(f"""
        SELECT 
            v.registration_number,
            v.project_name,
            v.company_name,
            v.location,
            v.depot,

            v.chassis_number,
            v.motor_no,
            v.mac_id,

            v.vehicle_type,
            v.vehicle_category,
            v.seating_capacity,
            v.length,
            v.vehicle_registration_date,

            v.battery_type,
            v.battery_capacity,

            mt.model_number,
            mt.category,
            vd.vendor_name,
            ms.specs

        FROM dashboard_vehicle v
        LEFT JOIN dashboard_vehicletype mt ON v.model_id = mt.id
        LEFT JOIN dashboard_vendor vd ON mt.vendor_id = vd.id
        LEFT JOIN dashboard_specification ms ON mt.id = ms.model_type_id

        {where_clause}

        ORDER BY v.updated_date DESC
        LIMIT :limit
        """)

        params["limit"] = limit

        result = db.execute(query, params)
        rows = result.mappings().all()

        formatted = [
            {
                "registration_number": clean(row.get("registration_number")),

                "vehicle": {
                    "project_name": clean(row.get("project_name")),
                    "company_name": clean(row.get("company_name")),
                    "location": clean(row.get("location")),
                    "depot": clean(row.get("depot")),

                    "chassis_number": clean(row.get("chassis_number")),
                    "motor_no": clean(row.get("motor_no")),
                    "mac_id": clean(row.get("mac_id")),

                    "vehicle_type": clean(row.get("vehicle_type")),
                    "vehicle_category": clean(row.get("vehicle_category")),
                    "seating_capacity": row.get("seating_capacity"),
                    "length": clean(row.get("length")),
                    "vehicle_registration_date": row.get("vehicle_registration_date"),

                    "battery_type": clean(row.get("battery_type")),
                    "battery_capacity": clean(row.get("battery_capacity")),
                },

                "model": {
                    "model_number": clean(row.get("model_number")),
                    "category": clean(row.get("category")),
                    "vendor": clean(row.get("vendor_name")),
                    "specifications": row.get("specs"),
                }
            }
            for row in rows
        ]

        duration = round(time.time() - start_time, 3)

        return {
            "data": formatted,
            "count": len(formatted),
            "duration_sec": duration
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(str(e))
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------
# BASE ENDPOINT
# ---------------------------------------------------------
@router.get("/vehicle-master")
def get_vehicle_master_base(
    request: Request,
    registration_number: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    company_name: Optional[str] = Query(None, min_length=2, max_length=100),
    vehicle_type: Optional[str] = Query(None, min_length=2, max_length=50),
    vehicle_category: Optional[str] = Query(None, min_length=2, max_length=50),
    depot: Optional[str] = Query(None, min_length=2, max_length=50),
    limit: int = Query(1000, le=10000),
    db: Session = Depends(get_db),
):
    start_time = time.time()

    try:
        filters = []
        params = {}

        if registration_number:
            filters.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)

        if spv:
            filters.append("project_name = :spv")
            params["spv"] = validate_spv_strict(spv)

        if company_name:
            filters.append("company_name ILIKE :company_name")
            params["company_name"] = f"%{company_name}%"

        if vehicle_type:
            filters.append("UPPER(vehicle_type) = :vehicle_type")
            params["vehicle_type"] = validate_vehicle_type(vehicle_type)

        if vehicle_category:
            filters.append("vehicle_category ILIKE :vehicle_category")
            params["vehicle_category"] = f"%{vehicle_category}%"

        if depot:
            filters.append("depot ILIKE :depot")
            params["depot"] = f"%{depot}%"

        where_clause = ""
        if filters:
            where_clause = "WHERE " + " AND ".join(filters)

        query = text(f"""
        SELECT
            registration_number,
            project_name,
            company_name,
            location,
            depot,

            chassis_number,
            motor_no,
            mac_id,

            vehicle_type,
            vehicle_category,
            seating_capacity,
            length,
            vehicle_registration_date,

            battery_type,
            battery_capacity,
            updated_date
        FROM dashboard_vehicle
        {where_clause}
        ORDER BY updated_date DESC
        LIMIT :limit
        """)

        params["limit"] = limit

        result = db.execute(query, params)
        rows = result.mappings().all()

        formatted = [
            {
                "registration_number": clean(row.get("registration_number")),
                "project_name": clean(row.get("project_name")),
                "company_name": clean(row.get("company_name")),
                "location": clean(row.get("location")),
                "depot": clean(row.get("depot")),

                "chassis_number": clean(row.get("chassis_number")),
                "motor_no": clean(row.get("motor_no")),
                "mac_id": clean(row.get("mac_id")),

                "vehicle_type": clean(row.get("vehicle_type")),
                "vehicle_category": clean(row.get("vehicle_category")),
                "seating_capacity": row.get("seating_capacity"),
                "length": clean(row.get("length")),
                "vehicle_registration_date": row.get("vehicle_registration_date"),

                "battery_type": clean(row.get("battery_type")),
                "battery_capacity": clean(row.get("battery_capacity")),

                "updated_date": row.get("updated_date"),
            }
            for row in rows
        ]

        duration = round(time.time() - start_time, 3)

        return {
            "data": formatted,
            "count": len(formatted),
            "duration_sec": duration
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(str(e))
        raise HTTPException(status_code=500, detail="Internal Server Error")


# ---------------------------------------------------------
# BASIC VEHICLE DETAILS ENDPOINT
# ---------------------------------------------------------
@router.get("/vehicle-master/basic-details")
def get_vehicle_basic_details(
    request: Request,
    registration_number: Optional[str] = Query(None),
    spv: Optional[str] = Query(None),
    depot: Optional[str] = Query(None, min_length=2, max_length=50),
    vehicle_type: Optional[str] = Query(None, min_length=2, max_length=50),
    limit: int = Query(1000, le=10000),
    db: Session = Depends(get_db),
):
    start_time = time.time()

    try:
        filters = []
        params = {}

        if registration_number:
            filters.append("registration_number = :registration_number")
            params["registration_number"] = validate_registration_number(registration_number)

        if spv:
            filters.append("project_name = :spv")
            params["spv"] = validate_spv_strict(spv)

        if depot:
            filters.append("depot ILIKE :depot")
            params["depot"] = f"%{depot}%"

        if vehicle_type:
            filters.append("UPPER(vehicle_type) = :vehicle_type")
            params["vehicle_type"] = validate_vehicle_type(vehicle_type)

        where_clause = ""
        if filters:
            where_clause = "WHERE " + " AND ".join(filters)

        query = text(f"""
        SELECT
            registration_number,
            project_name,
            depot,
            vehicle_type,
            length,
            battery_capacity
        FROM dashboard_vehicle
        {where_clause}
        ORDER BY updated_date DESC
        LIMIT :limit
        """)

        params["limit"] = limit

        result = db.execute(query, params)
        rows = result.mappings().all()

        formatted = [
            {
                "registration_number": clean(row.get("registration_number")),
                "project_name": clean(row.get("project_name")),
                "depot": clean(row.get("depot")),
                "vehicle_type": clean(row.get("vehicle_type")),
                "length": clean(row.get("length")),
                "battery_capacity": clean(row.get("battery_capacity")),
            }
            for row in rows
        ]

        duration = round(time.time() - start_time, 3)

        return {
            "data": formatted,
            "count": len(formatted),
            "duration_sec": duration
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(str(e))
        raise HTTPException(status_code=500, detail="Internal Server Error")