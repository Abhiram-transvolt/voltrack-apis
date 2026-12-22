"""The one place that says what each SPV (project) is and how its data is fetched.

Adding or changing an SPV happens HERE, once. Everything else is derived from this table:
  - dashboard/vendor_spv_list.py  (VENDOR_SPV_LIST, VENDOR_SPV_LIST_SOH)
  - vehicle/vendor_spv_list.py    (SPV_VENDOR_MAP)
  - battery temp-vs-SOC routing   (which API, which TWINS slug)

Keep this module free of model/view imports so any app can import it.
"""
import threading
from dataclasses import dataclass, replace
from typing import Optional

BMS_RAW_PARSED = "bms_raw_parsed"  # /raw-parsed/bms-raw-parsed
BMS = "bms"                        # /bms/updated
DEFAULT_VOLTAGE_LIMITS = (700, 614)


@dataclass(frozen=True)
class SpvConfig:
    vendor: str                         # vendor sent to the BMS / TWINS APIs
    soh_vendor: str                     # vendor used by the SOH endpoints (differs for MBMT, UMT)
    bms_api: str = BMS                  # which BMS endpoint serves this SPV
    twins_setting: Optional[str] = None  # settings name that overrides the TWINS slug, if any
    code: str = ""                      # 3-letter code used in record ids, e.g. "NGP" in BIL-NGP-9710-02678

    # ---- Per-project behaviour. Filled in to match the lists still hardcoded around the app;
    #      pages are being moved over to read it from here (phase 1 of the onboarding refactor).
    fleet_size: int = 0
    features: frozenset = frozenset()          # gated pages/links this project has, see FEATURES
    soh_api_vendor: Optional[str] = None       # daily-SOH service vendor, when it differs from soh_vendor
    soh_new_api: bool = False                  # on the newer daily-SOH endpoint
    soh_stale: bool = False                    # SOH updates rarely, so look further back
    timestamp_vendors: tuple = ()              # Vehicle Timestamps vendors; empty means (vendor,)
    alerts_vendor: Optional[str] = None        # DTC events API vendor, when it differs from vendor
    temperature_source: Optional[str] = None   # full-day report: "unified", "raw_parsed" or None
    voltage_source: Optional[str] = None       # same, for voltage
    missing_pack_c: bool = False               # reports packs A and B only
    swappable_batteries: bool = False
    confined_site: bool = False                # live tracker zooms in further
    show_type_length: bool = False             # extra columns on Vehicle Timestamps
    dtc_extra_column: bool = False             # extra column on the DTC alerts table
    voltage_limits: tuple = DEFAULT_VOLTAGE_LIMITS  # (over, under) volts for voltage alarms
    energy_target: Optional[float] = None      # kWh/km line on the energy chart
    odometer_floor: int = 0                    # odometer readings at or below this are ignored
    tracker_spv: Optional[str] = None          # live tracker's own spelling of the project
    twins_prefix: Optional[str] = None         # TWINS_<prefix>_VENDOR / _SPV settings; "" = TWINS_VENDOR / TWINS_SPV
    twins_default_spv: Optional[str] = None    # TWINS project name when the setting is not set
    tracker_aliases: tuple = ()                # other spellings the tracker accepts
    tracker_color: str = "blue"
    tracker_order: int = 1000                  # place in the tracker's project switcher
    twins_spv: Optional[str] = None            # spv sent to TWINS, when not the lowercased key
    soc_jumps_vendor: Optional[str] = None     # vendor the SOC jump/drop pages send, see those views
    multi_pack: bool = False                   # Temperature & SOC page shows per-pack charts
    raw_columns_like: Optional[str] = None     # Raw Data Dump uses the column lists of this project

    # Home page card. Blank values are worked out from the project key.
    home_order: int = 1000                     # lower comes first
    title: str = ""
    side_label: str = ""
    color: str = "indigo"                      # Tailwind colour name
    motor_temp_daily: bool = False             # Motor Temp vs Time uses the daily-maximum service, not raw readings
    temperature_reported: bool = True          # False: the home card says temperature is not reported yet
    coming_soon: frozenset = frozenset()       # pages shown as "Coming soon", see dashboard/coming_soon.py


FEATURES = frozenset({"soh", "dtc", "cell_voltage", "globaltracker", "iplt_links", "raw_data_dump"})


def _features(*names):
    unknown = set(names) - FEATURES
    if unknown:
        raise ValueError(f"unknown project feature(s): {sorted(unknown)}")
    return frozenset(names)


# Order matters: it is the order projects are listed in the app.
SPV_REGISTRY = {
    "ULTRATECH": SpvConfig(
        vendor="intangles", soh_vendor="intangles", bms_api=BMS_RAW_PARSED, code="ULT", fleet_size=70,
        features=_features("soh", "dtc", "iplt_links", "raw_data_dump"),
        soh_new_api=True, alerts_vendor="iplt", energy_target=1.7, soc_jumps_vendor="intangles",
        twins_prefix="", twins_default_spv="ultratech", home_order=10, color="blue"),
    "NAGPUR": SpvConfig(
        vendor="eka", soh_vendor="eka", bms_api=BMS_RAW_PARSED, twins_setting="TWINS_NAGPUR_SPV",
        code="NGP", fleet_size=250,
        features=_features("soh", "dtc", "cell_voltage", "globaltracker", "raw_data_dump"),
        soh_new_api=True, temperature_source="raw_parsed", voltage_source="raw_parsed",
        show_type_length=True, dtc_extra_column=True, energy_target=1.2, tracker_spv="nagpur", tracker_order=30,
        twins_prefix="NAGPUR", twins_default_spv="nagpur", tracker_aliases=("NAGPUR",), tracker_color="orange",
        multi_pack=True, home_order=40, color="indigo"),
    "MBMT": SpvConfig(
        vendor="intangles", soh_vendor="eka", code="MBM", fleet_size=57,
        features=_features("soh", "dtc", "cell_voltage", "globaltracker", "raw_data_dump"),
        soh_new_api=True, soh_stale=True, timestamp_vendors=("eka", "intangles"),
        temperature_source="unified", voltage_source="unified", missing_pack_c=True,
        show_type_length=True, energy_target=1.2, odometer_floor=80000, tracker_spv="MBMT", tracker_order=20,
        twins_prefix="MBMT", twins_default_spv="mbmt", tracker_color="purple", multi_pack=True,
        home_order=20, title="MBMT", color="orange"),
    "UMT": SpvConfig(
        vendor="intangles", soh_vendor="eka", code="UMT", fleet_size=20,
        features=_features("soh", "dtc", "cell_voltage", "globaltracker", "raw_data_dump"),
        soh_new_api=True, soh_stale=True, timestamp_vendors=("eka", "intangles"),
        temperature_source="unified", voltage_source="unified", missing_pack_c=True,
        show_type_length=True, energy_target=1.2, odometer_floor=80000, tracker_spv="UMT", tracker_order=10,
        twins_prefix="UMT", twins_default_spv="UMT", tracker_color="blue", multi_pack=True,
        home_order=30, title="UMT", color="teal"),
    "VECV": SpvConfig(
        vendor="intangles", soh_vendor="intangles", code="VEC", fleet_size=65,
        features=_features("globaltracker", "raw_data_dump"),
        show_type_length=True, tracker_spv="VECV", tracker_order=40,
        twins_prefix="VECV", twins_default_spv="vecv", tracker_aliases=("vecv",), tracker_color="cyan",
        home_order=50, title="VECV", color="violet"),
    "STAR_CEMENT": SpvConfig(
        vendor="propel", soh_vendor="propel", code="STC", fleet_size=5,
        features=_features("soh", "globaltracker", "raw_data_dump"),
        soh_new_api=True, voltage_limits=(675, 565), tracker_spv="STAR_CEMENT", tracker_order=50,
        twins_prefix="STARCEMENT", twins_default_spv="STAR_CEMENT",
        tracker_aliases=("star_cement", "starcement", "STARCEMENT"), tracker_color="teal",
        home_order=60, side_label="STAR", color="rose"),
    "JM_BAXI": SpvConfig(
        vendor="eim", soh_vendor="eim", code="JMB", fleet_size=36,
        features=_features("globaltracker", "raw_data_dump"),
        soh_api_vendor="intangles", temperature_source="raw_parsed", voltage_source="raw_parsed",
        swappable_batteries=True, confined_site=True, tracker_spv="JM_BAXI", tracker_order=70,
        twins_prefix="JM_BAXI", twins_default_spv="JM_BAXI", tracker_aliases=("jm_baxi",), tracker_color="amber",
        home_order=70, title="JM Baxi", color="cyan"),
    "GTI": SpvConfig(
        vendor="eim", soh_vendor="eim", code="GTI", fleet_size=30,
        features=_features("globaltracker", "raw_data_dump"),
        soh_api_vendor="intangles", temperature_source="raw_parsed", voltage_source="raw_parsed",
        swappable_batteries=True, confined_site=True, tracker_spv="GTI", tracker_order=60,
        twins_prefix="GTI", twins_default_spv="GTI", tracker_aliases=("gti",), tracker_color="pink",
        home_order=90, title="GTI", color="fuchsia"),
    "JINDAL_STEEL_CEMENT": SpvConfig(
        vendor="qucev", soh_vendor="qucev", code="JSC", fleet_size=25,
        twins_spv="JINDAL_STEEL_CEMENT", soc_jumps_vendor="qucev",
        motor_temp_daily=True,                 # no raw motor readings for this fleet, only a daily maximum
        temperature_reported=False,            # the vendor sends no battery temperature yet
        coming_soon=frozenset({"temp_soc", "high_temp", "high_temp_events", "temp_diff", "high_temp_alarms"}),
        home_order=80, side_label="JINDAL"),
}

# ---- Projects added from the Onboard Project screen ----------------------------------------
# The entries above are built in and cannot be changed from the screen. Added projects are stored
# in the database and merged into SPV_REGISTRY at run time (dashboard/services/project_onboarding.py).
BUILT_IN_PROJECTS = frozenset(SPV_REGISTRY)
_BUILT_IN_CONFIGS = dict(SPV_REGISTRY)
_DERIVED = []
_WRITE_LOCK = threading.RLock()   # (container, build) pairs, rebuilt in place so that imports of them stay current


def derived(build):
    """A dict, set or list worked out from the registry, kept up to date when projects are added."""
    container = build()
    _DERIVED.append((container, build))
    return container


def set_added_projects(added, coming_soon=None):
    """Make ``added`` ({key: SpvConfig}) the complete set of projects on top of the built-in ones.

    ``coming_soon`` ({built-in key: page keys}) is the only thing the screen changes on a built-in one.

    Readers take no lock, so the order matters: anything new goes into SPV_REGISTRY first and into the
    derived containers after it, and anything removed leaves the derived containers first and
    SPV_REGISTRY last. A reader that finds a key in a derived container can then always look it up.
    """
    with _WRITE_LOCK:
        for key, original in _BUILT_IN_CONFIGS.items():
            pages = (coming_soon or {}).get(key)
            SPV_REGISTRY[key] = original if pages is None else replace(original, coming_soon=frozenset(pages))
        added = {key: config for key, config in added.items() if key not in BUILT_IN_PROJECTS}
        SPV_REGISTRY.update(added)
        gone = [k for k in SPV_REGISTRY if k not in BUILT_IN_PROJECTS and k not in added]
        for container, build in _DERIVED:          # 1. additions (and values that changed)
            if not isinstance(container, list):
                container.update(build())
        for container, _build in _DERIVED:         # 2. removed projects leave the derived containers first
            if not isinstance(container, list):
                for item in [i for i in container if i in gone]:
                    container.pop(item) if isinstance(container, dict) else container.discard(item)
        for key in gone:                           # 3. then the registry itself
            del SPV_REGISTRY[key]
        for container, build in _DERIVED:          # 4. anything else that no longer applies; lists replaced whole
            fresh = build()
            if isinstance(container, list):
                container[:] = fresh
                continue
            for item in [i for i in container if i not in fresh]:
                container.pop(item) if isinstance(container, dict) else container.discard(item)


# ---- Derived views (names kept so existing imports keep working) -------------------------
VENDOR_SPV_LIST = derived(lambda: {spv: [c.vendor] for spv, c in SPV_REGISTRY.items()})
VENDOR_SPV_LIST_SOH = derived(lambda: {spv: [c.soh_vendor] for spv, c in SPV_REGISTRY.items()})
SPV_VENDOR_MAP = derived(lambda: {spv: c.vendor for spv, c in SPV_REGISTRY.items()})


DEFAULT_PROJECT_CODE = "GEN"  # for a blank or unknown project


def project_code_for(spv: str) -> str:
    """Short code for a project name ('Nagpur' -> 'NGP'); 'GEN' when blank or not in the registry."""
    key = (spv or "").strip().upper().replace(" ", "_")
    config = SPV_REGISTRY.get(key)
    return (config.code if config and config.code else DEFAULT_PROJECT_CODE)


def bms_api_for(spv: str) -> str:
    """'bms_raw_parsed' or 'bms'. Unknown SPVs use the general /bms endpoint."""
    config = SPV_REGISTRY.get((spv or "").upper())
    return config.bms_api if config else BMS


def twins_spv_for(spv: str) -> str:
    """The SPV string the TWINS API expects: lowercase, unless settings override it."""
    spv = spv or ""
    config = SPV_REGISTRY.get(spv.upper())
    if config and config.twins_setting:
        from django.conf import settings
        return getattr(settings, config.twins_setting, spv.lower())
    return (config and config.twins_spv) or spv.lower()


# ---- Lookups -----------------------------------------------------------------------------
def config_for(spv):
    """The project's config, or None for a blank or unknown project."""
    return SPV_REGISTRY.get((spv or "").strip().upper())


def has_feature(spv, feature):
    if feature not in FEATURES:
        raise ValueError(f"unknown project feature: {feature!r}")
    config = config_for(spv)
    return bool(config) and feature in config.features


def projects_with(feature):
    return {spv for spv in SPV_REGISTRY if has_feature(spv, feature)}


def display_title(spv):
    config = config_for(spv)
    return (config.title if config else "") or (spv or "").replace("_", " ").title()


def home_order():
    """Project keys in the order the home page lists them."""
    return sorted(SPV_REGISTRY, key=lambda spv: SPV_REGISTRY[spv].home_order)


def projects_where(flag):
    """Projects for which the config field ``flag`` is set."""
    return {spv for spv, c in SPV_REGISTRY.items() if getattr(c, flag)}

