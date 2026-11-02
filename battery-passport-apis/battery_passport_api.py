"""
Battery Passport APIs — read/write the `battery_master` table in the Voltrack
prod DB (the table is owned by the Django app; this service only reads/writes
rows, it never migrates it).

    GET   /battery-passport                       list + filters + pagination
    GET   /battery-passport/{registration_number} one full record
    POST  /battery-passport                       create (409 if it exists)
    PATCH /battery-passport/{registration_number} partial update
    POST  /battery-passport/bulk                  upsert up to 500 records

Speed: plain parameterised SQL (no ORM), explicit column lists, the bulk
endpoint writes in one transaction grouped by column set.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Literal, Optional
import json
import logging
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api_auth_service import get_db
from voltrack_job_apis.parameter_validator import validate_registration_number

router = APIRouter()

logger = logging.getLogger("battery_passport_api")
logger.setLevel(logging.INFO)

# Timestamps are IST (no DST, so a fixed offset is exact).
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

STATUS_CHOICES = Literal["AVAILABLE", "INSTALLED", "IN_SERVICE", "RETIRED", "RECYCLED"]
CATEGORY_CHOICES = Literal["LMT", "EV", "INDUSTRIAL", "STATIONARY_BESS"]
DEFAULT_STATUS = "INSTALLED"
BULK_MAX = 500


# ---------------------------------------------------------
# Field types
# ---------------------------------------------------------
def S(n: int):
    return Annotated[Optional[str], StringConstraints(strip_whitespace=True, max_length=n)]


def D(max_digits: int, decimal_places: int):
    return Annotated[Optional[Decimal], Field(max_digits=max_digits, decimal_places=decimal_places)]


Text = Optional[str]
JList = Annotated[Optional[List[Any]], Field(max_length=200)]
UInt = Annotated[Optional[int], Field(ge=0, le=2_147_483_647)]


class BatteryPassportBase(BaseModel):
    """Every writable column except registration_number. All optional."""
    model_config = ConfigDict(extra="forbid")

    chassis_no: S(100) = None
    battery_pack_a: S(100) = None
    battery_pack_b: S(100) = None
    battery_pack_c: S(100) = None
    physical_check_pack_a: S(100) = None
    physical_check_pack_b: S(100) = None
    physical_check_pack_c: S(100) = None
    model: S(100) = None
    depot: S(100) = None
    manufacturer: S(150) = None
    chemistry: S(50) = None
    manufacturing_date: Optional[date] = None
    manufacturing_batch: S(100) = None
    nominal_voltage_v: D(10, 2) = None
    nominal_capacity_ah: D(10, 2) = None
    nominal_energy_kwh: D(10, 2) = None
    usable_energy_kwh: D(10, 2) = None
    status: Optional[STATUS_CHOICES] = None

    # General battery and manufacturer information
    battery_passport_id: S(255) = None
    battery_identification_code: S(255) = None
    responsible_economic_operator_id: S(255) = None
    manufacturing_place: S(255) = None
    battery_category: Optional[CATEGORY_CHOICES] = None
    battery_weight_kg: D(10, 3) = None

    # Compliance, labels & certifications
    eu_declaration_of_conformity: Text = None
    eu_declaration_of_conformity_id: S(255) = None
    test_reports_results: Text = None
    separate_collection_symbol: Text = None
    labels_symbols_meaning: Text = None
    cadmium_lead_symbol: Text = None

    # Materials and composition
    critical_raw_materials: Text = None
    component_materials_name: JList = None
    component_materials_cas_number: JList = None
    component_materials_composition_percent: JList = None
    hazardous_substances_name: JList = None
    hazardous_substances_hazard_class: JList = None
    hazardous_substances_identifiers: JList = None
    hazardous_substances_location: JList = None
    hazardous_substances_concentration_range: JList = None
    substances_impact_statement: Text = None

    # Carbon footprint
    carbon_footprint_kg_per_kwh: D(12, 4) = None
    carbon_footprint_share_raw_material: D(6, 2) = None
    carbon_footprint_share_manufacturing: D(6, 2) = None
    carbon_footprint_share_distribution: D(6, 2) = None
    carbon_footprint_share_end_of_life: D(6, 2) = None
    carbon_footprint_performance_class: S(10) = None
    carbon_footprint_study_link: Text = None

    # Supply chain due diligence
    due_diligence_report_info: Text = None
    third_party_supply_chain_assurances: Text = None
    eu_taxonomy_disclosure_statement: Text = None
    sustainability_report: Text = None

    # Circularity and resource efficiency
    removal_manual: Text = None
    disassembly_dismantling_manual: Text = None
    spare_parts_supplier_address: S(255) = None
    spare_parts_supplier_email: S(255) = None
    spare_parts_supplier_web: Text = None
    component_part_numbers: Text = None
    extinguishing_agent: S(50) = None
    safety_measures_instructions: Text = None
    recycled_nickel_preconsumer_percent: D(6, 2) = None
    recycled_cobalt_preconsumer_percent: D(6, 2) = None
    recycled_lithium_preconsumer_percent: D(6, 2) = None
    recycled_lead_preconsumer_percent: D(6, 2) = None
    recycled_nickel_postconsumer_percent: D(6, 2) = None
    recycled_cobalt_postconsumer_percent: D(6, 2) = None
    recycled_lithium_postconsumer_percent: D(6, 2) = None
    recycled_lead_postconsumer_percent: D(6, 2) = None
    renewable_content_percent: D(6, 2) = None
    eol_role_waste_prevention: Text = None
    eol_role_separate_collection: Text = None
    eol_collection_takeback_info: Text = None

    # Performance and durability
    certified_usable_battery_energy_kwh: D(10, 3) = None
    initial_self_discharge_rate_percent_per_month: D(6, 3) = None
    rated_capacity_ah: D(10, 2) = None
    minimum_voltage_v: D(10, 2) = None
    maximum_voltage_v: D(10, 2) = None
    original_power_capability_w: D(12, 2) = None
    max_permitted_battery_power_w: D(12, 2) = None
    power_to_energy_ratio_percent: D(8, 2) = None
    initial_round_trip_efficiency_percent: D(6, 2) = None
    round_trip_efficiency_at_50pct_cycle_life_percent: D(6, 2) = None
    initial_internal_resistance_cell_ohm: D(12, 6) = None
    initial_internal_resistance_pack_ohm: D(12, 6) = None
    initial_internal_resistance_module_ohm: D(12, 6) = None
    expected_cycle_life: UInt = None
    cycle_life_reference_test: S(255) = None
    cycle_life_test_c_rate: D(8, 3) = None
    capacity_threshold_for_exhaustion_percent: D(6, 2) = None
    soce_threshold_for_exhaustion_percent: D(6, 2) = None
    warranty_period_years: UInt = None
    date_put_into_service: Optional[date] = None
    temp_range_idle_lower_c: D(6, 2) = None
    temp_range_idle_upper_c: D(6, 2) = None

    @field_validator("*", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        # "" / whitespace-only means "no value", same as the read side's clean().
        if isinstance(v, str) and v.strip() == "":
            return None
        return v


class BatteryPassportCreate(BatteryPassportBase):
    registration_number: str

    @field_validator("registration_number")
    @classmethod
    def _reg(cls, v):
        try:
            return validate_registration_number(v)
        except HTTPException as e:
            raise ValueError(e.detail)


class BatteryPassportBulk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: Annotated[List[BatteryPassportCreate], Field(min_length=1, max_length=BULK_MAX)]


# ---------------------------------------------------------
# Column metadata (derived from the models, so they never drift)
# ---------------------------------------------------------
WRITABLE_COLUMNS = list(BatteryPassportBase.model_fields.keys())
JSON_COLUMNS = {c for c in WRITABLE_COLUMNS if c.startswith(("component_materials_", "hazardous_substances_"))}
# NOT NULL in the DB: a null from the caller means "leave default", never "set NULL".
NOT_NULL_COLUMNS = JSON_COLUMNS | {"status", "battery_passport_id"}

ALL_COLUMNS = ["id", "registration_number"] + WRITABLE_COLUMNS + ["created_at", "updated_at"]
SUMMARY_COLUMNS = [
    "id", "registration_number", "chassis_no", "model", "depot", "manufacturer", "chemistry",
    "status", "battery_category", "battery_passport_id", "battery_pack_a", "battery_pack_b",
    "battery_pack_c", "nominal_energy_kwh", "updated_at",
]


def _value_expr(col: str) -> str:
    return f"CAST(:{col} AS jsonb)" if col in JSON_COLUMNS else f":{col}"


def _prepare(values: Dict[str, Any]) -> Dict[str, Any]:
    """Drop forbidden nulls and serialise JSON columns for the driver."""
    out = {}
    for k, v in values.items():
        if v is None and k in NOT_NULL_COLUMNS:
            continue
        out[k] = json.dumps(v) if k in JSON_COLUMNS else v
    return out


def _fill_insert_defaults(values: Dict[str, Any]) -> None:
    """Defaults for NOT NULL columns the DB has no default for (insert only)."""
    values.setdefault("status", DEFAULT_STATUS)
    values.setdefault("battery_passport_id", str(uuid.uuid4()))  # NOT NULL + UNIQUE in the DB
    for c in JSON_COLUMNS:
        values.setdefault(c, "[]")


def _conflict_detail(exc: IntegrityError, reg: Optional[str] = None) -> str:
    """Name the real violated constraint instead of assuming a duplicate registration."""
    name = getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or ""
    if "battery_passport_id" in name:
        return "battery_passport_id is already used by another record."
    if "registration_number" in name:
        return f"Battery passport for '{reg}' already exists." if reg else "registration_number already exists."
    return "Request conflicts with existing data (integrity constraint)."


def _row(r) -> Dict[str, Any]:
    return {k: v for k, v in r.items() if not k.startswith("_")}


# ---------------------------------------------------------
# GET list
# ---------------------------------------------------------
@router.get("/battery-passport")
def list_battery_passports(
    request: Request,
    registration_number: Optional[str] = Query(None),
    chassis_no: Optional[str] = Query(None, min_length=2, max_length=100),
    battery_serial: Optional[str] = Query(None, min_length=2, max_length=100,
                                          description="Exact match on battery pack A, B or C serial"),
    battery_passport_id: Optional[str] = Query(None, max_length=255),
    depot: Optional[str] = Query(None, min_length=2, max_length=100),
    model: Optional[str] = Query(None, min_length=2, max_length=100),
    manufacturer: Optional[str] = Query(None, min_length=2, max_length=150),
    chemistry: Optional[str] = Query(None, min_length=2, max_length=50),
    battery_status: Optional[STATUS_CHOICES] = Query(None, alias="status"),
    battery_category: Optional[CATEGORY_CHOICES] = Query(None),
    updated_after: Optional[datetime] = Query(None, description="ISO timestamp; for incremental sync"),
    view: Literal["summary", "full"] = Query("full"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    start = time.time()
    filters, params = [], {}

    if registration_number:
        filters.append("registration_number = :registration_number")
        params["registration_number"] = validate_registration_number(registration_number)
    if chassis_no:
        filters.append("chassis_no = :chassis_no")
        params["chassis_no"] = chassis_no.strip()
    if battery_serial:
        filters.append("(battery_pack_a = :bs OR battery_pack_b = :bs OR battery_pack_c = :bs)")
        params["bs"] = battery_serial.strip()
    if battery_passport_id:
        filters.append("battery_passport_id = :battery_passport_id")
        params["battery_passport_id"] = battery_passport_id.strip()
    for col, val in (("depot", depot), ("model", model), ("manufacturer", manufacturer), ("chemistry", chemistry)):
        if val:
            filters.append(f"{col} ILIKE :{col}")
            params[col] = f"%{val.strip()}%"
    if battery_status:
        filters.append("status = :status")
        params["status"] = battery_status
    if battery_category:
        filters.append("battery_category = :battery_category")
        params["battery_category"] = battery_category
    if updated_after:
        filters.append("updated_at > :updated_after")
        params["updated_after"] = updated_after if updated_after.tzinfo else updated_after.replace(tzinfo=IST)

    where = "WHERE " + " AND ".join(filters) if filters else ""
    cols = ", ".join(SUMMARY_COLUMNS if view == "summary" else ALL_COLUMNS)
    params.update(limit=limit, offset=offset)

    try:
        rows = db.execute(text(f"""
            SELECT {cols}, COUNT(*) OVER() AS _total
            FROM battery_master
            {where}
            ORDER BY updated_at DESC, id DESC
            LIMIT :limit OFFSET :offset
        """), params).mappings().all()
    except Exception:
        logger.exception("list_battery_passports failed")
        raise HTTPException(status_code=500, detail="Internal Server Error")

    total = rows[0]["_total"] if rows else 0
    if not rows and offset:
        total = db.execute(text(f"SELECT COUNT(*) FROM battery_master {where}"), params).scalar()

    return jsonable_encoder({
        "data": [_row(r) for r in rows],
        "count": len(rows),
        "total": total,
        "limit": limit,
        "offset": offset,
        "duration_sec": round(time.time() - start, 3),
    })


# ---------------------------------------------------------
# GET one
# ---------------------------------------------------------
@router.get("/battery-passport/{registration_number}")
def get_battery_passport(registration_number: str, db: Session = Depends(get_db)):
    reg = validate_registration_number(registration_number)
    row = db.execute(
        text(f"SELECT {', '.join(ALL_COLUMNS)} FROM battery_master WHERE registration_number = :r"),
        {"r": reg},
    ).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail=f"No battery passport for '{reg}'.")
    return jsonable_encoder({"data": dict(row)})


# ---------------------------------------------------------
# POST create
# ---------------------------------------------------------
@router.post("/battery-passport", status_code=status.HTTP_201_CREATED)
def create_battery_passport(payload: BatteryPassportCreate, db: Session = Depends(get_db)):
    values = _prepare(payload.model_dump(exclude_unset=True))
    _fill_insert_defaults(values)
    now = datetime.now(IST)
    values.update(created_at=now, updated_at=now)

    cols = list(values)
    sql = text(f"""
        INSERT INTO battery_master ({', '.join(cols)})
        VALUES ({', '.join(_value_expr(c) if c in JSON_COLUMNS else f':{c}' for c in cols)})
        RETURNING {', '.join(ALL_COLUMNS)}
    """)
    try:
        row = db.execute(sql, values).mappings().one()
        db.commit()
    except IntegrityError as e:
        db.rollback()
        logger.warning("create_battery_passport conflict: %s", e.orig)
        raise HTTPException(status_code=409, detail=_conflict_detail(e, payload.registration_number))
    except Exception:
        db.rollback()
        logger.exception("create_battery_passport failed")
        raise HTTPException(status_code=500, detail="Internal Server Error")
    return jsonable_encoder({"data": dict(row)})


# ---------------------------------------------------------
# PATCH update (only the fields sent are changed; explicit null clears one)
# ---------------------------------------------------------
@router.patch("/battery-passport/{registration_number}")
def update_battery_passport(registration_number: str, payload: BatteryPassportBase,
                            db: Session = Depends(get_db)):
    reg = validate_registration_number(registration_number)
    values = _prepare(payload.model_dump(exclude_unset=True))
    if not values:
        raise HTTPException(status_code=400, detail="No updatable fields in request body.")
    values.update(updated_at=datetime.now(IST), _reg=reg)

    sets = ", ".join(f"{c} = {_value_expr(c)}" for c in values if c != "_reg")
    try:
        row = db.execute(text(f"""
            UPDATE battery_master SET {sets}
            WHERE registration_number = :_reg
            RETURNING {', '.join(ALL_COLUMNS)}
        """), values).mappings().first()
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=_conflict_detail(e, reg))
    except Exception:
        db.rollback()
        logger.exception("update_battery_passport failed")
        raise HTTPException(status_code=500, detail="Internal Server Error")
    if not row:
        raise HTTPException(status_code=404, detail=f"No battery passport for '{reg}'.")
    return jsonable_encoder({"data": dict(row)})


# ---------------------------------------------------------
# POST bulk upsert
# ---------------------------------------------------------
@router.post("/battery-passport/bulk")
def bulk_upsert_battery_passports(payload: BatteryPassportBulk, db: Session = Depends(get_db)):
    """
    Insert-or-update by registration_number in ONE transaction (all or nothing).
    Existing rows only get the fields present in their item; fields left out
    are untouched. Duplicate registration numbers inside one request are
    rejected, since which one wins would be ambiguous.
    """
    start = time.time()
    regs = [i.registration_number for i in payload.items]
    dupes = sorted({r for r in regs if regs.count(r) > 1})
    if dupes:
        raise HTTPException(status_code=400, detail=f"Duplicate registration_number in request: {dupes}")

    now = datetime.now(IST)
    groups: Dict[frozenset, List[Dict[str, Any]]] = {}
    for item in payload.items:
        raw = item.model_dump(exclude_unset=True)
        values = _prepare(raw)
        values["registration_number"] = item.registration_number
        provided = frozenset(values) - {"registration_number"}
        row = dict(values)
        # insert-only defaults for NOT NULL columns the item didn't send
        _fill_insert_defaults(row)
        row.update(created_at=now, updated_at=now)
        groups.setdefault(provided, []).append(row)

    try:
        for provided, rows in groups.items():
            cols = list(rows[0])
            update_cols = sorted(provided) + ["updated_at"]
            db.execute(text(f"""
                INSERT INTO battery_master ({', '.join(cols)})
                VALUES ({', '.join(_value_expr(c) for c in cols)})
                ON CONFLICT (registration_number) DO UPDATE SET
                    {', '.join(f'{c} = EXCLUDED.{c}' for c in update_cols)}
            """), rows)
        db.commit()
    except IntegrityError as e:
        db.rollback()
        logger.warning("bulk_upsert_battery_passports conflict: %s", e.orig)
        raise HTTPException(status_code=409, detail=_conflict_detail(e))
    except Exception:
        db.rollback()
        logger.exception("bulk_upsert_battery_passports failed")
        raise HTTPException(status_code=500, detail="Internal Server Error")

    return {"processed": len(payload.items), "duration_sec": round(time.time() - start, 3)}
