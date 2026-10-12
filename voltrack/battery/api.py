from typing import Optional

from django.contrib.auth import authenticate
from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from ninja import NinjaAPI
from ninja.security import django_auth

from battery.auth import (
    decode_token,
    get_user_from_payload,
    issue_access_token,
    issue_token_pair,
    jwt_auth,
)
from battery.models import BatteryMaster, BatteryUsageHistory
from battery.schemas import (
    BatteryMasterIn,
    BatteryMasterOut,
    BatteryMasterUpdate,
    BatteryUsageHistoryIn,
    BatteryUsageHistoryOut,
    BatteryUsageHistoryUpdate,
    ErrorOut,
    TokenObtainIn,
    TokenPairOut,
    TokenRefreshIn,
    TokenRefreshOut,
)

# JWT is tried before the session+CSRF auth on every operation below, so a mobile
# request (Authorization: Bearer <token>, no cookies) authenticates via JWT and
# never touches CSRF; a browser request (no Authorization header) falls through
# to the existing session+CSRF check, unchanged. See battery/auth.py.
battery_master_api = NinjaAPI(
    urls_namespace="battery_master_api",
    auth=[jwt_auth, django_auth],
    title="Battery Master API",
)

# These BatteryMaster columns are JSONField(default=list) — NOT NULL at the DB
# level, storing a list of materials/hazardous-substance entries. The web form
# sends them as a comma-separated string (or nothing at all), and a client that
# omits/blanks them sends null — neither of which the column accepts as-is.
_JSON_LIST_FIELDS = (
    "component_materials_name",
    "component_materials_cas_number",
    "component_materials_composition_percent",
    "hazardous_substances_name",
    "hazardous_substances_hazard_class",
    "hazardous_substances_identifiers",
    "hazardous_substances_location",
    "hazardous_substances_concentration_range",
)


def _normalize_json_list_fields(data):
    for field in _JSON_LIST_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if value is None:
            data[field] = []
        elif isinstance(value, str):
            data[field] = [item.strip() for item in value.split(",") if item.strip()]
    return data


# ── Auth (mobile) ────────────────────────────────────────────────────────────

@battery_master_api.post("/auth/token/", auth=None, response={200: TokenPairOut, 401: ErrorOut})
def obtain_token(request, payload: TokenObtainIn):
    user = authenticate(request, username=payload.username, password=payload.password)
    if user is None or not user.is_active:
        return 401, {"detail": "Invalid username or password."}
    return 200, issue_token_pair(user)


@battery_master_api.post("/auth/token/refresh/", auth=None, response={200: TokenRefreshOut, 401: ErrorOut})
def refresh_token(request, payload: TokenRefreshIn):
    token_payload = decode_token(payload.refresh, "refresh")
    if not token_payload:
        return 401, {"detail": "Invalid or expired refresh token."}
    user = get_user_from_payload(token_payload)
    if not user:
        return 401, {"detail": "Invalid refresh token."}
    return 200, issue_access_token(user)


# ── Battery Master ───────────────────────────────────────────────────────────

@battery_master_api.get("/master/", response=list[BatteryMasterOut])
def list_battery_master(request, depot: Optional[str] = None):
    queryset = BatteryMaster.objects.all()
    if depot:
        queryset = queryset.filter(depot=depot)
    return queryset[:500]


@battery_master_api.get("/master/{battery_id}/", response=BatteryMasterOut)
def get_battery_master(request, battery_id: int):
    return get_object_or_404(BatteryMaster, id=battery_id)


@battery_master_api.post("/master/", response={201: BatteryMasterOut, 409: ErrorOut})
def create_battery_master(request, payload: BatteryMasterIn):
    data = _normalize_json_list_fields(payload.dict())
    try:
        battery = BatteryMaster.objects.create(**data)
    except IntegrityError:
        return 409, {"detail": f"A battery master record for '{data['registration_number']}' already exists."}
    return 201, battery


@battery_master_api.put("/master/{battery_id}/", response={200: BatteryMasterOut, 404: ErrorOut, 409: ErrorOut})
def update_battery_master(request, battery_id: int, payload: BatteryMasterUpdate):
    battery = get_object_or_404(BatteryMaster, id=battery_id)
    # Merge only the fields the client actually sent — a mobile client sending a
    # partial payload should not blank out every field it left out.
    data = _normalize_json_list_fields(payload.dict(exclude_unset=True))
    for field, value in data.items():
        setattr(battery, field, value)
    try:
        battery.save()
    except IntegrityError:
        return 409, {"detail": f"A battery master record for '{battery.registration_number}' already exists."}
    return 200, battery


@battery_master_api.delete("/master/{battery_id}/", response={204: None})
def delete_battery_master(request, battery_id: int):
    battery = get_object_or_404(BatteryMaster, id=battery_id)
    battery.delete()
    return 204, None


# ── Battery Usage History ────────────────────────────────────────────────────

@battery_master_api.get("/master/{battery_id}/usage/", response=list[BatteryUsageHistoryOut])
def list_battery_usage_history(request, battery_id: int):
    battery = get_object_or_404(BatteryMaster, id=battery_id)
    return battery.usage_history.all()


@battery_master_api.get("/master/{battery_id}/usage/{entry_id}/", response=BatteryUsageHistoryOut)
def get_battery_usage_history(request, battery_id: int, entry_id: int):
    return get_object_or_404(BatteryUsageHistory, id=entry_id, battery_id=battery_id)


@battery_master_api.post("/master/{battery_id}/usage/", response={201: BatteryUsageHistoryOut, 409: ErrorOut})
def create_battery_usage_history(request, battery_id: int, payload: BatteryUsageHistoryIn):
    battery = get_object_or_404(BatteryMaster, id=battery_id)
    data = payload.dict()
    try:
        entry = BatteryUsageHistory.objects.create(battery=battery, **data)
    except IntegrityError:
        return 409, {"detail": f"A usage history entry for {data['date']} already exists for this battery."}
    return 201, entry


@battery_master_api.put("/master/{battery_id}/usage/{entry_id}/", response={200: BatteryUsageHistoryOut, 409: ErrorOut})
def update_battery_usage_history(request, battery_id: int, entry_id: int, payload: BatteryUsageHistoryUpdate):
    entry = get_object_or_404(BatteryUsageHistory, id=entry_id, battery_id=battery_id)
    data = payload.dict(exclude_unset=True)
    for field, value in data.items():
        setattr(entry, field, value)
    try:
        entry.save()
    except IntegrityError:
        return 409, {"detail": f"A usage history entry for {entry.date} already exists for this battery."}
    return 200, entry


@battery_master_api.delete("/master/{battery_id}/usage/{entry_id}/", response={204: None})
def delete_battery_usage_history(request, battery_id: int, entry_id: int):
    entry = get_object_or_404(BatteryUsageHistory, id=entry_id, battery_id=battery_id)
    entry.delete()
    return 204, None
