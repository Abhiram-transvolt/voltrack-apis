"""Projects added from the Onboard Project screen: loading, checking and saving them."""
import logging
import re
import time

from django.db import transaction

from dashboard import spv_registry as reg
from dashboard.coming_soon import PAGES

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 15        # how long another server process may lag behind a change
COLORS = ("indigo", "blue", "teal", "green", "lime", "amber", "orange", "red", "rose", "pink", "purple", "cyan")
FEATURE_LABELS = {
    "soh": "Battery health (SOH)",
    "dtc": "DTC alerts",
    "cell_voltage": "Cell voltage reports",
    "globaltracker": "Global Tracker",
    "raw_data_dump": "Raw data dump",
}
DATA_SOURCES = ("", "unified", "raw_parsed")

_next_refresh = 0.0


def build_config(data, position=0):
    """Stored form data -> SpvConfig."""
    features = frozenset(data.get("features") or ()) & reg.FEATURES
    vendor = data["vendor"]
    return reg.SpvConfig(
        vendor=vendor,
        soh_vendor=data.get("soh_vendor") or vendor,
        code=data["code"],
        fleet_size=int(data.get("fleet_size") or 0),
        features=features,
        soh_new_api="soh" in features,
        bms_api=data.get("bms_api") or reg.BMS,
        twins_spv=data.get("twins_spv") or None,
        soc_jumps_vendor=vendor,
        temperature_source=data.get("temperature_source") or None,
        voltage_source=data.get("voltage_source") or None,
        multi_pack=bool(data.get("multi_pack")),
        show_type_length=bool(data.get("show_type_length")),
        energy_target=float(data["energy_target"]) if data.get("energy_target") else None,
        tracker_spv=data["key"] if "globaltracker" in features else None,
        twins_default_spv=data.get("twins_spv") or data["key"].lower(),
        color=data.get("color") if data.get("color") in COLORS else "indigo",
        home_order=1000 + position,
        coming_soon=frozenset(data.get("coming_soon") or ()),
    )


def refresh_projects(force=False):
    """Load added projects into the registry, at most every REFRESH_SECONDS unless forced.

    A database problem (including the table not being migrated yet) leaves the registry as it was.
    """
    global _next_refresh
    now = time.monotonic()
    if not force and now < _next_refresh:
        return
    _next_refresh = now + REFRESH_SECONDS
    try:
        from dashboard.models import OnboardedProject
        with transaction.atomic():
            rows = list(OnboardedProject.objects.values_list("key", "config"))
    except Exception as exc:
        logger.warning("Could not load onboarded projects: %s", exc)
        return
    added, soon = {}, {}
    for position, (key, data) in enumerate(rows):
        if key in reg.BUILT_IN_PROJECTS:
            soon[key] = frozenset(data.get("coming_soon") or ())
            continue
        try:
            added[key] = build_config({**data, "key": key}, position)
        except Exception:
            logger.exception("Ignoring onboarded project %s: its saved settings are invalid", key)
    current_added = {k: v for k, v in reg.SPV_REGISTRY.items() if k not in reg.BUILT_IN_PROJECTS}
    current_soon = {k: reg.SPV_REGISTRY[k].coming_soon for k in reg.BUILT_IN_PROJECTS
                    if reg.SPV_REGISTRY[k].coming_soon}
    if added != current_added or {k: v for k, v in soon.items() if v} != current_soon:
        reg.set_added_projects(added, soon)


def key_from_name(name):
    return re.sub(r"[^A-Z0-9]+", "_", (name or "").upper()).strip("_")


def validate(data, existing_key=None):
    """-> (clean data, {field: message}). ``existing_key`` is set when editing."""
    clean = {f: (data.get(f) or "").strip() for f in (
        "name", "code", "vendor", "soh_vendor", "fleet_size", "color", "twins_spv",
        "bms_api", "temperature_source", "voltage_source", "energy_target")}
    clean["features"] = [f for f in data.get("features", []) if f in FEATURE_LABELS]
    clean["coming_soon"] = [p for p in data.get("coming_soon", []) if p in PAGES]
    clean["multi_pack"] = bool(data.get("multi_pack"))
    clean["show_type_length"] = bool(data.get("show_type_length"))
    clean["key"] = existing_key or key_from_name(clean["name"])
    clean["code"] = clean["code"].upper()
    clean["vendor"] = clean["vendor"].lower()
    clean["soh_vendor"] = clean["soh_vendor"].lower()
    if not clean["fleet_size"] and parse_lines(data.get("vehicles")):
        clean["fleet_size"] = str(len(parse_lines(data.get("vehicles"))))
    errors = {}
    refresh_projects(force=True)

    if not existing_key:
        from dashboard.models import Project
        from dashboard.project_routing import DASHBOARD_GLOBAL_SEGMENTS, PROJECT_SCOPED_TOP_LEVEL_SEGMENTS
        key = clean["key"]
        taken = DASHBOARD_GLOBAL_SEGMENTS | PROJECT_SCOPED_TOP_LEVEL_SEGMENTS | {"admin", "static", "media", "api"}
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,49}", key):
            errors["name"] = "Start with a letter and use at least two letters or numbers."
        elif key in reg.SPV_REGISTRY:
            errors["name"] = f"{key} already exists."
        elif key.lower().replace("_", "-") in taken:
            errors["name"] = "This name is already used by a page address."
        elif Project.objects.filter(name__iexact=key).exclude(name=key).exists():
            errors["name"] = "A project with this name exists with different capital letters."

    used = {c.code for k, c in reg.SPV_REGISTRY.items() if k != clean["key"]} | {reg.DEFAULT_PROJECT_CODE}
    if not re.fullmatch(r"[A-Z]{3}", clean["code"]):
        errors["code"] = "Use exactly 3 letters."
    elif clean["code"] in used:
        errors["code"] = f"{clean['code']} is already used."
    for field in ("vendor", "soh_vendor"):
        if (clean[field] or field == "vendor") and not re.fullmatch(r"[a-z0-9_-]{2,30}", clean[field]):
            errors[field] = "Enter the vendor exactly as the APIs expect it (letters and numbers)."
    if not re.fullmatch(r"[0-9]{1,5}", clean["fleet_size"]) or int(clean["fleet_size"]) > 10000:
        errors["fleet_size"] = "Enter a whole number up to 10000."
    if clean["twins_spv"] and not re.fullmatch(r"[A-Za-z0-9_ -]{2,50}", clean["twins_spv"]):
        errors["twins_spv"] = "Use letters, numbers, spaces, - or _."
    if clean["energy_target"]:
        try:
            if not 0 < float(clean["energy_target"]) < 20:
                raise ValueError
        except ValueError:
            errors["energy_target"] = "Enter a number such as 1.2."
    if clean["bms_api"] not in ("", reg.BMS, reg.BMS_RAW_PARSED):
        errors["bms_api"] = "Unknown choice."
    for field in ("temperature_source", "voltage_source"):
        if clean[field] not in DATA_SOURCES:
            errors[field] = "Unknown choice."
    return clean, errors


def unused_color():
    """The first card colour no project uses yet."""
    used = {config.color for config in reg.SPV_REGISTRY.values()}
    return next((color for color in COLORS if color not in used), COLORS[0])


def presets():
    """Settings a new project can copy from an existing one."""
    return {key: {
        "vendor": c.vendor,
        "soh_vendor": "" if c.soh_vendor == c.vendor else c.soh_vendor,
        "features": sorted(c.features & set(FEATURE_LABELS)),
        "bms_api": "" if c.bms_api == reg.BMS else c.bms_api,
        "energy_target": c.energy_target or "",
        "temperature_source": c.temperature_source or "",
        "voltage_source": c.voltage_source or "",
        "multi_pack": c.multi_pack,
        "show_type_length": c.show_type_length,
    } for key, c in reg.SPV_REGISTRY.items()}


def taken_names():
    """Project keys a new project cannot use."""
    from dashboard.project_routing import DASHBOARD_GLOBAL_SEGMENTS, PROJECT_SCOPED_TOP_LEVEL_SEGMENTS
    reserved = DASHBOARD_GLOBAL_SEGMENTS | PROJECT_SCOPED_TOP_LEVEL_SEGMENTS | {"admin", "static", "media", "api"}
    return sorted(set(reg.SPV_REGISTRY) | {slug.upper().replace("-", "_") for slug in reserved})


def parse_lines(text):
    """One item per line (commas also split), in order, without repeats."""
    items = (item.strip() for item in re.split(r"[\n,;]+", text or ""))
    return list(dict.fromkeys(item for item in items if item))


def add_records(key, groups=(), depots=(), vehicles=()):
    """The admin set-up for a project: RBAC entry, group access, depots and vehicles. Only adds."""
    from dashboard.models import Depot, GroupAccess, Project, Vehicle

    with transaction.atomic():
        project, _ = Project.objects.get_or_create(name=key)
        if not project.is_active:
            project.is_active = True
            project.save(update_fields=["is_active"])
        for access in GroupAccess.objects.filter(pk__in=groups):
            access.projects.add(project)
        for name in depots:
            Depot.objects.get_or_create(project=project, name=name[:150])
        added, skipped = 0, []
        for number in vehicles:
            number = number.upper().replace(" ", "")[:50]
            if Vehicle.objects.filter(registration_number__iexact=number).exists():
                skipped.append(number)
                continue
            Vehicle.objects.create(registration_number=number, project_name=key)
            added += 1
    return {"vehicles_added": added, "vehicles_skipped": skipped}


def save_project(clean, user, **records):
    """Create or update an added project and its admin set-up."""
    from dashboard.models import OnboardedProject

    key = clean["key"]
    config = {k: v for k, v in clean.items() if k not in ("key", "name")}
    with transaction.atomic():
        row, created = OnboardedProject.objects.get_or_create(key=key, defaults={"created_by": user})
        row.config = config
        row.save()
        result = add_records(key, **records)
    refresh_projects(force=True)
    return {"created": created, **result}


def set_coming_soon(key, pages, user):
    """Choose which pages of any project, built in or added, show "Coming soon"."""
    from dashboard.models import OnboardedProject

    pages = [p for p in pages if p in PAGES]
    built_in = key in reg.BUILT_IN_PROJECTS
    with transaction.atomic():
        row = OnboardedProject.objects.filter(key=key).first()
        if built_in and not pages:
            if row:
                row.delete()
        else:
            row = row or OnboardedProject(key=key, created_by=user, config={})
            row.config = {**row.config, "coming_soon": pages}
            row.save()
    refresh_projects(force=True)


def remove_project(key):
    """Take an added project off the app. Its depots, vehicles and history are kept."""
    from dashboard.models import OnboardedProject, Project

    if key in reg.BUILT_IN_PROJECTS:
        return False
    with transaction.atomic():
        deleted, _ = OnboardedProject.objects.filter(key=key).delete()
        if deleted:
            Project.objects.filter(name=key).update(is_active=False)
    refresh_projects(force=True)
    return bool(deleted)
