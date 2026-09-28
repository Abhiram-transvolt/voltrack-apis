from datetime import date as date_type
from decimal import Decimal
from typing import Optional

from ninja import ModelSchema, Schema

from battery.models import BatteryMaster

# Every BatteryMaster column is optional on create/update except registration_number
# (the model's own unique, non-nullable identifier) — computed from the model so the
# ~90-field Battery Passport column set never needs to be hand-listed here.
_BATTERY_MASTER_OPTIONAL_FIELDS = [
    f.name for f in BatteryMaster._meta.fields
    if f.name not in ("id", "registration_number", "created_at", "updated_at")
]


class BatteryMasterIn(ModelSchema):
    class Meta:
        model = BatteryMaster
        exclude = ["id", "created_at", "updated_at"]
        fields_optional = _BATTERY_MASTER_OPTIONAL_FIELDS


class BatteryMasterUpdate(ModelSchema):
    """Same fields as BatteryMasterIn, but every field (including
    registration_number) is optional — used for PUT, where the resource is
    already identified by the URL and the client may send a partial payload."""
    class Meta:
        model = BatteryMaster
        exclude = ["id", "created_at", "updated_at"]
        fields_optional = "__all__"


class BatteryMasterOut(ModelSchema):
    class Meta:
        model = BatteryMaster
        fields = "__all__"


class BatteryUsageHistoryIn(Schema):
    date: date_type
    distance_km: Decimal = Decimal("0")
    energy_charged_kwh: Decimal = Decimal("0")
    energy_discharged_kwh: Decimal = Decimal("0")
    cycle_count: Decimal = Decimal("0")
    soh_percent: Optional[Decimal] = None
    capacity_kwh: Optional[Decimal] = None
    max_temperature: Optional[Decimal] = None
    min_temperature: Optional[Decimal] = None
    thermal_event_count: int = 0


class BatteryUsageHistoryUpdate(Schema):
    date: Optional[date_type] = None
    distance_km: Optional[Decimal] = None
    energy_charged_kwh: Optional[Decimal] = None
    energy_discharged_kwh: Optional[Decimal] = None
    cycle_count: Optional[Decimal] = None
    soh_percent: Optional[Decimal] = None
    capacity_kwh: Optional[Decimal] = None
    max_temperature: Optional[Decimal] = None
    min_temperature: Optional[Decimal] = None
    thermal_event_count: Optional[int] = None


class BatteryUsageHistoryOut(Schema):
    id: int
    battery_id: int
    date: date_type
    distance_km: Decimal
    energy_charged_kwh: Decimal
    energy_discharged_kwh: Decimal
    cycle_count: Decimal
    soh_percent: Optional[Decimal] = None
    capacity_kwh: Optional[Decimal] = None
    max_temperature: Optional[Decimal] = None
    min_temperature: Optional[Decimal] = None
    thermal_event_count: int


class TokenObtainIn(Schema):
    username: str
    password: str


class TokenPairOut(Schema):
    access: str
    refresh: str
    expires_in: int


class TokenRefreshIn(Schema):
    refresh: str


class TokenRefreshOut(Schema):
    access: str
    expires_in: int


class ErrorOut(Schema):
    detail: str


class ProjectOut(Schema):
    code: str
    name: str
    slug: str


class AssignPackIn(Schema):
    """Mobile 'map this battery' form: a scanned pack serial that didn't
    resolve to any vehicle gets attached to one here. Deliberately narrow —
    just enough to identify the vehicle and record the serial; full passport
    detail entry stays in the web admin (see resolve_battery_scan in api.py
    for why a scan can come back unmapped in the first place)."""
    registration_number: str
    pack_slot: str  # "a" | "b" | "c" -> battery_pack_a/b/c
    serial: str
    model: Optional[str] = None
    chassis_no: Optional[str] = None
    depot: Optional[str] = None
    force: bool = False
