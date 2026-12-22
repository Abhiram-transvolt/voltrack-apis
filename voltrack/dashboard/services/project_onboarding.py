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

TEXT_FIELDS = ("name", "code", "vendor", "soh_vendor", "fleet_size", "color", "twins_spv", "bms_api",
               "temperature_source", "voltage_source", "energy_target", "soh_api_vendor", "alerts_vendor",
               "soc_jumps_vendor", "timestamp_vendors", "title", "side_label", "raw_columns_like",
               "voltage_over", "voltage_under", "odometer_floor")
FLAG_FIELDS = ("multi_pack", "show_type_length", "soh_stale", "motor_temp_daily", "temperature_missing",
               "missing_pack_c", "swappable_batteries", "dtc_extra_column")
VENDOR_FIELDS = ("vendor", "soh_vendor", "soh_api_vendor", "alerts_vendor", "soc_jumps_vendor")
VENDOR_PATTERN = r"[a-z0-9_-]{2,30}"

BMS_OPTIONS = (("", "Standard"), (reg.BMS_RAW_PARSED, "Raw parsed"))
TEMPERATURE_OPTIONS = (("", "Coming soon"), ("unified", "Unified data"), ("raw_parsed", "Raw parsed data"))
VOLTAGE_OPTIONS = (("", "Not available"), ("unified", "Unified data"), ("raw_parsed", "Raw parsed data"))

# Step 3 of the wizard: (group, note, ((name, label, kind, pages that use it, example), ...)).
# kind: text, number, flag, or the name of an options list. ``pages`` is shown under each box.
SETTING_GROUPS = (
    ("Vendor names", "Leave a box blank when it is the same as the vendor in step 1.", (
        ("soh_vendor", "Battery health vendor", "text", "Home page card, Battery Health (SOH)", "qucev"),
        ("soh_api_vendor", "Daily battery health vendor", "text", "Battery Health (SOH): daily and per vehicle data", "intangles"),
        ("alerts_vendor", "DTC alerts vendor", "text", "DTC Alerts, DTC Guide", "intangles"),
        ("soc_jumps_vendor", "SOC jump and drop vendor", "text",
         "SOC Jumps & Drops report and menu page, Vehicle Dashboard history", "qucev"),
        ("timestamp_vendors", "Timestamps vendors, separated by commas", "text",
         "Vehicle Timestamps, when more than one vendor reports vehicles", "intangles, iplt"),
        ("twins_spv", "Name on the live data server (TWINS)", "text",
         "Timestamps, Temperature & SOC (today), Vehicle Dashboard live data, Raw Data Dump live tab", "acme_cement"),
    )),
    ("Where the data comes from", "", (
        ("bms_api", "Battery data API", "bms", "Temperature & SOC vs Time, voltage over time", ""),
        ("temperature_source", "Full-day temperature report", "temperature", "Full-day Temperature report", ""),
        ("voltage_source", "Full-day voltage report", "voltage", "Full-day Voltage report", ""),
        ("motor_temp_daily", "Only a daily maximum motor temperature is available", "flag",
         "Motor Temperature vs Time", ""),
        ("soh_stale", "Battery health updates rarely, so look further back", "flag", "Battery Health (SOH)", ""),
        ("raw_columns_like", "Raw data dump columns: copy from", "columns",
         "Raw Data Dump, history and live tabs. Needed when Raw data dump is ticked", ""),
    )),
    ("Fleet details", "", (
        ("multi_pack", "Vehicles have more than one battery pack", "flag", "Temperature & SOC vs Time", ""),
        ("missing_pack_c", "Vehicles have no pack C", "flag", "Voltage Differential report", ""),
        ("show_type_length", "Show vehicle type and length", "flag", "Vehicle Timestamps", ""),
        ("dtc_extra_column", "Show the extra DTC column", "flag", "DTC Alerts table and download", ""),
        ("swappable_batteries", "Batteries can be swapped", "flag", "Battery Master, Swap History", ""),
        ("temperature_missing", "The vendor sends no battery temperature yet", "flag", "Home page temperature card", ""),
    )),
    ("Limits and targets", "", (
        ("energy_target", "Energy target (kWh/km)", "number", "Energy Consumption chart", "1.2"),
        ("voltage_over", "Over-voltage limit (V)", "number", "Over / Under Voltage alarms (700 when blank)", "700"),
        ("voltage_under", "Under-voltage limit (V)", "number", "Over / Under Voltage alarms (614 when blank)", "614"),
        ("odometer_floor", "Ignore odometer readings up to", "number", "Battery Health (SOH)", "0"),
    )),
    ("Names on the home page", "", (
        ("title", "Home page title, if different", "text", "Home page card, project selector", ""),
        ("side_label", "Sidebar label, if different", "text", "Home page card, sidebar", ""),
    )),
)
SETTING_NAMES = [field[0] for _, _, fields in SETTING_GROUPS for field in fields]
SETTING_TEXT_NAMES = [field[0] for _, _, fields in SETTING_GROUPS for field in fields if field[2] != "flag"]


def raw_column_projects():
    """Projects whose raw data columns a new project can copy."""
    from dashboard.raw_data_columns import projects_with_columns
    return sorted(projects_with_columns() & set(reg.SPV_REGISTRY))


def advanced_fields(form, errors):
    """The step 3 boxes, filled from ``form`` (a dict), ready for the template."""
    options = {"bms": BMS_OPTIONS, "temperature": TEMPERATURE_OPTIONS, "voltage": VOLTAGE_OPTIONS,
               "columns": (("", "None"),) + tuple((key, key.replace("_", " ").title()) for key in raw_column_projects())}
    groups = []
    for title, note, fields in SETTING_GROUPS:
        boxes = []
        for name, label, kind, pages, example in fields:
            value = form.get(name)
            boxes.append({"name": name, "label": label, "kind": kind, "pages": pages, "example": example,
                          "value": bool(value) if kind == "flag" else (value if value is not None else ""),
                          "options": options.get(kind, ()), "error": errors.get(name, "")})
        groups.append({"title": title, "note": note, "fields": boxes})
    return groups


def config_from_form(form, key):
    """A config good enough for the data check, from a form that may be half filled in."""
    clean = clean_fields(form)
    return build_config({**clean, "key": key, "code": "", "features": list(FEATURE_LABELS)})

_next_refresh = 0.0


def _number(value, cast):
    """``cast(value)``, or None when blank or not a number."""
    try:
        return cast(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _volts(value):
    number = float(value)
    return int(number) if number.is_integer() else number


def build_config(data, position=0):
    """Stored form data -> SpvConfig."""
    features = frozenset(data.get("features") or ()) & reg.FEATURES
    vendor = data["vendor"]
    over, under = _number(data.get("voltage_over"), _volts), _number(data.get("voltage_under"), _volts)
    return reg.SpvConfig(
        vendor=vendor,
        soh_vendor=data.get("soh_vendor") or vendor,
        code=data["code"],
        fleet_size=_number(data.get("fleet_size"), int) or 0,
        features=features,
        soh_new_api="soh" in features,
        soh_api_vendor=data.get("soh_api_vendor") or None,
        soh_stale=bool(data.get("soh_stale")),
        bms_api=data.get("bms_api") or reg.BMS,
        twins_spv=data.get("twins_spv") or None,
        timestamp_vendors=tuple(parse_lines(data.get("timestamp_vendors"))),
        alerts_vendor=data.get("alerts_vendor") or None,
        soc_jumps_vendor=data.get("soc_jumps_vendor") or vendor,
        temperature_source=data.get("temperature_source") or None,
        voltage_source=data.get("voltage_source") or None,
        multi_pack=bool(data.get("multi_pack")),
        missing_pack_c=bool(data.get("missing_pack_c")),
        swappable_batteries=bool(data.get("swappable_batteries")),
        show_type_length=bool(data.get("show_type_length")),
        dtc_extra_column=bool(data.get("dtc_extra_column")),
        voltage_limits=(over, under) if over and under else reg.DEFAULT_VOLTAGE_LIMITS,
        energy_target=_number(data.get("energy_target"), float),
        odometer_floor=_number(data.get("odometer_floor"), int) or 0,
        tracker_spv=data["key"] if "globaltracker" in features else None,
        twins_default_spv=data.get("twins_spv") or data["key"].lower(),
        raw_columns_like=data.get("raw_columns_like") or None,
        motor_temp_daily=bool(data.get("motor_temp_daily")),
        temperature_reported=not data.get("temperature_missing"),
        title=data.get("title") or "",
        side_label=data.get("side_label") or "",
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


def clean_fields(data):
    """Form data as text and flags, trimmed and lowercased where the APIs expect it. Nothing is rejected here."""
    clean = {f: str(data.get(f) or "").strip() for f in TEXT_FIELDS}
    clean["features"] = [f for f in data.get("features", []) if f in FEATURE_LABELS]
    clean["coming_soon"] = [p for p in data.get("coming_soon", []) if p in PAGES]
    for flag in FLAG_FIELDS:
        clean[flag] = bool(data.get(flag))
    clean["code"] = clean["code"].upper()
    for field in VENDOR_FIELDS:
        clean[field] = clean[field].lower()
    clean["timestamp_vendors"] = ", ".join(v.lower() for v in parse_lines(clean["timestamp_vendors"]))
    clean["raw_columns_like"] = clean["raw_columns_like"].upper()
    return clean


def validate(data, existing_key=None):
    """-> (clean data, {field: message}). ``existing_key`` is set when editing."""
    clean = clean_fields(data)
    clean["key"] = existing_key or key_from_name(clean["name"])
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
    for field in VENDOR_FIELDS:
        if (clean[field] or field == "vendor") and not re.fullmatch(VENDOR_PATTERN, clean[field]):
            errors[field] = "Enter the vendor exactly as the APIs expect it (letters and numbers)."
    for vendor in parse_lines(clean["timestamp_vendors"]):
        if not re.fullmatch(VENDOR_PATTERN, vendor):
            errors["timestamp_vendors"] = "Enter vendors exactly as the APIs expect them, separated by commas."
    for field in ("title", "side_label"):
        if clean[field] and not re.fullmatch(r"[A-Za-z0-9 &.\-]{1,40}", clean[field]):
            errors[field] = "Use letters, numbers, spaces, & . or -."
    if clean["raw_columns_like"] and clean["raw_columns_like"] not in raw_column_projects():
        errors["raw_columns_like"] = "Pick one of the listed projects."
    elif "raw_data_dump" in clean["features"] and not clean["raw_columns_like"]:
        errors["raw_columns_like"] = "Pick the project whose raw data columns this one should use, or untick Raw data dump."
    limits = [clean["voltage_over"], clean["voltage_under"]]
    if any(limits):
        try:
            over, under = (float(v) for v in limits)
            if not 0 < under < over < 2000:
                raise ValueError
        except ValueError:
            errors["voltage_over"] = "Enter both limits as numbers, the over-voltage limit higher than the under-voltage one."
    if clean["odometer_floor"] and not re.fullmatch(r"[0-9]{1,7}", clean["odometer_floor"]):
        errors["odometer_floor"] = "Enter a whole number."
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
    from dashboard.raw_data_columns import projects_with_columns
    own_columns = projects_with_columns()
    return {key: {
        "vendor": c.vendor,
        "soh_vendor": "" if c.soh_vendor == c.vendor else c.soh_vendor,
        "soh_api_vendor": c.soh_api_vendor or "",
        "alerts_vendor": c.alerts_vendor or "",
        "soc_jumps_vendor": "" if c.soc_jumps_vendor in (None, c.vendor) else c.soc_jumps_vendor,
        "timestamp_vendors": ", ".join(c.timestamp_vendors),
        "features": sorted(c.features & set(FEATURE_LABELS)),
        "bms_api": "" if c.bms_api == reg.BMS else c.bms_api,
        "energy_target": c.energy_target or "",
        "temperature_source": c.temperature_source or "",
        "voltage_source": c.voltage_source or "",
        "voltage_over": "" if c.voltage_limits == reg.DEFAULT_VOLTAGE_LIMITS else c.voltage_limits[0],
        "voltage_under": "" if c.voltage_limits == reg.DEFAULT_VOLTAGE_LIMITS else c.voltage_limits[1],
        "odometer_floor": c.odometer_floor or "",
        "raw_columns_like": key if key in own_columns else (c.raw_columns_like or ""),
        "multi_pack": c.multi_pack, "show_type_length": c.show_type_length, "soh_stale": c.soh_stale,
        "motor_temp_daily": c.motor_temp_daily, "temperature_missing": not c.temperature_reported,
        "missing_pack_c": c.missing_pack_c, "swappable_batteries": c.swappable_batteries,
        "dtc_extra_column": c.dtc_extra_column,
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
    from django.db.models.functions import Upper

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
        numbers = list(dict.fromkeys(n.upper().replace(" ", "")[:50] for n in vehicles))
        known = set()
        for start in range(0, len(numbers), 5000):      # a few big queries, not one per vehicle
            known.update(Vehicle.objects.annotate(upper_number=Upper("registration_number"))
                         .filter(upper_number__in=numbers[start:start + 5000])
                         .values_list("upper_number", flat=True))
        skipped = [n for n in numbers if n in known]
        fresh = [n for n in numbers if n not in known]
        Vehicle.objects.bulk_create(
            [Vehicle(registration_number=n, project_name=key) for n in fresh],
            batch_size=1000, ignore_conflicts=True)
        added = len(fresh)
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
