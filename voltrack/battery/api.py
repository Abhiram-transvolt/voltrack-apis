from typing import Optional

from django.contrib.auth import authenticate
from django.db import IntegrityError
from django.db.models import Q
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
    AssignPackIn,
    BatteryMasterIn,
    BatteryMasterOut,
    BatteryMasterUpdate,
    BatteryUsageHistoryIn,
    BatteryUsageHistoryOut,
    BatteryUsageHistoryUpdate,
    ErrorOut,
    ProjectOut,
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


@battery_master_api.get("/auth/projects/", response=list[ProjectOut])
def list_my_projects(request):
    """Projects the authenticated user may access, for the mobile app's
    post-login project picker (mirrors the web app's project switcher).
    Mirrors dashboard.project_routing.get_default_project_for_user: superusers
    are unconstrained (see all active projects), everyone else goes through
    RBACService.get_user_projects."""
    from dashboard.project_routing import normalize_project_code, project_to_slug
    from dashboard.services.rbacService import RBACService

    if getattr(request.user, "is_superuser", False):
        from dashboard.models import Project
        projects = Project.objects.filter(is_active=True)
    else:
        projects = RBACService.get_user_projects(request.user)

    out = []
    for project in projects:
        code = normalize_project_code(project.name)
        if not code:
            continue
        out.append({"code": code, "name": project.name, "slug": project_to_slug(code)})
    return out


# ── Battery Master ───────────────────────────────────────────────────────────

@battery_master_api.get("/master/", response=list[BatteryMasterOut])
def list_battery_master(request, depot: Optional[str] = None):
    queryset = BatteryMaster.objects.all()
    if depot:
        queryset = queryset.filter(depot=depot)
    return queryset[:500]


@battery_master_api.get("/master/passport/{passport_id}/", response={200: BatteryMasterOut, 404: ErrorOut})
def get_battery_passport(request, passport_id: str):
    """Look up a battery by its Battery Passport ID (battery_passport_id,
    unique and auto-generated on save — see BatteryMaster.save()). Used for
    labels we print ourselves via the admin's QR button, not the
    manufacturer's own QR (see resolve_battery_scan below for that)."""
    battery = BatteryMaster.objects.filter(battery_passport_id__iexact=passport_id).first()
    if not battery:
        return 404, {"detail": f"No battery found for passport ID '{passport_id}'."}
    return 200, battery


@battery_master_api.get("/master/scan/", response={200: BatteryMasterOut, 404: ErrorOut})
def resolve_battery_scan(request, code: str):
    """Resolve whatever a QR scan on a physical pack actually decodes to.
    Real battery labels (confirmed against a photographed EVE Power pack
    label) already carry a manufacturer QR encoding that pack's own S/N —
    not a Voltrack-generated identifier — so this matches against
    battery_pack_a/b/c first (whichever slot the tech recorded that serial
    in), falling back to battery_passport_id for labels we print ourselves.
    Case-insensitive/trimmed since scanned text isn't guaranteed to match
    casing exactly."""
    code = code.strip()
    battery = (
        BatteryMaster.objects.filter(
            Q(battery_pack_a__iexact=code)
            | Q(battery_pack_b__iexact=code)
            | Q(battery_pack_c__iexact=code)
            | Q(battery_passport_id__iexact=code)
        )
        .first()
    )
    if not battery:
        return 404, {"detail": f"No battery found for scanned code '{code}'."}
    return 200, battery


_PACK_SLOT_FIELDS = {"a": "battery_pack_a", "b": "battery_pack_b", "c": "battery_pack_c"}


@battery_master_api.post(
    "/master/assign-pack/",
    response={200: BatteryMasterOut, 201: BatteryMasterOut, 400: ErrorOut, 409: ErrorOut},
)
def assign_pack_to_vehicle(request, payload: AssignPackIn):
    """Mobile 'map this battery' flow: called when resolve_battery_scan
    came back 404 for a scanned serial, so the tech attaches it to a vehicle
    here instead — either an existing BatteryMaster row (by
    registration_number) or a newly created one. Guards against silently
    overwriting a different serial already in that slot, and against
    attaching a serial that's already recorded on a *different* vehicle
    (more likely an unswapped pack than a typo — that goes through the
    existing Swap History flow, not a silent overwrite here) unless the
    caller confirms with force=true."""
    slot_field = _PACK_SLOT_FIELDS.get(payload.pack_slot.strip().lower())
    if not slot_field:
        return 400, {"detail": "pack_slot must be one of 'a', 'b', 'c'."}

    serial = payload.serial.strip()
    if not serial:
        return 400, {"detail": "serial is required."}

    registration_number = payload.registration_number.strip()
    if not registration_number:
        return 400, {"detail": "registration_number is required."}

    # Checked against all three pack slots, not just the one the caller
    # named — the slot is just a position label on *this* vehicle's row, not
    # an attribute of the physical pack, so a serial sitting in another
    # vehicle's battery_pack_b is exactly as much a conflict as one in its
    # battery_pack_a would be.
    conflict = (
        BatteryMaster.objects.filter(
            Q(battery_pack_a__iexact=serial) | Q(battery_pack_b__iexact=serial) | Q(battery_pack_c__iexact=serial)
        )
        .exclude(registration_number__iexact=registration_number)
        .first()
    )
    if conflict and not payload.force:
        conflict_slot = next(
            slot for slot, field in _PACK_SLOT_FIELDS.items()
            if (getattr(conflict, field, None) or "").strip().lower() == serial.lower()
        )
        return 409, {
            "detail": (
                f"This serial is already recorded on vehicle '{conflict.registration_number}' "
                f"(pack {conflict_slot.upper()}). If this pack was swapped to this vehicle, "
                "resubmit with force=true to reassign it."
            )
        }

    battery, created = BatteryMaster.objects.get_or_create(
        registration_number__iexact=registration_number,
        defaults={"registration_number": registration_number},
    )

    existing_value = getattr(battery, slot_field)
    if existing_value and existing_value.strip().lower() != serial.lower() and not payload.force:
        return 409, {
            "detail": (
                f"Pack {payload.pack_slot.upper()} on '{battery.registration_number}' already has a "
                f"different serial recorded ('{existing_value}'). Resubmit with force=true to overwrite."
            )
        }

    setattr(battery, slot_field, serial)
    if payload.model:
        battery.model = payload.model
    if payload.chassis_no:
        battery.chassis_no = payload.chassis_no
    # Only stamp the depot on a new row or one that has none - mapping a pack
    # onto an existing vehicle must not silently move it to the caller's
    # project.
    if payload.depot and (created or not battery.depot):
        battery.depot = payload.depot

    try:
        battery.save()
    except IntegrityError:
        return 409, {"detail": f"A battery master record for '{registration_number}' already exists."}

    return (201 if created else 200), battery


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
