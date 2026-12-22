"""Safety net for moving per-project lists into dashboard/spv_registry.py.

``SnapshotTests`` records what each list and map said before the move. ``RegistryMatchesTests`` checks that the
registry holds the same answers. While a list is being moved, keep the snapshot value unchanged and
only change where it is read from: a failure means behaviour changed.
"""
import importlib

from django.conf import settings
from django.test import SimpleTestCase

from dashboard import spv_registry as reg

ALL = {"ULTRATECH", "NAGPUR", "MBMT", "UMT", "VECV", "STAR_CEMENT", "JM_BAXI", "GTI", "JINDAL_STEEL_CEMENT"}


def module(name):
    # import_module: several view modules share their name with a view function.
    return importlib.import_module(name)


# ---- today's values ------------------------------------------------------------------------
HEALTH_NEW_API = {"ULTRATECH", "NAGPUR", "MBMT", "UMT", "STAR_CEMENT"}
HEALTH_STALE = {"MBMT", "UMT"}
HEALTH_COMING_SOON = {"VECV", "GTI", "JM_BAXI", "JINDAL_STEEL_CEMENT"}
DTC_NO_DATA = {"STAR_CEMENT", "JM_BAXI", "GTI", "VECV", "JINDAL_STEEL_CEMENT"}
CELL_DATA = {"UMT", "MBMT", "NAGPUR"}
PACK_C_MISSING = {"UMT", "MBMT"}
UNIFIED = {"MBMT", "UMT"}
RAW_PARSED = {"NAGPUR", "JM_BAXI", "GTI"}
TEMPERATURE_COMING_SOON = {"ULTRATECH", "VECV", "STAR_CEMENT", "JINDAL_STEEL_CEMENT"}
SWAPPABLE = {"GTI", "JM_BAXI"}
TRACKER_LINKS = {"MBMT", "UMT", "NAGPUR", "STAR_CEMENT", "VECV", "JM_BAXI", "GTI"}
SOH_VENDORS = {"ULTRATECH": "intangles", "NAGPUR": "eka", "MBMT": "eka", "UMT": "eka", "VECV": "intangles",
               "STAR_CEMENT": "propel", "JM_BAXI": "intangles", "GTI": "intangles",
               "JINDAL_STEEL_CEMENT": "qucev"}
TIMESTAMP_VENDORS = {"eka": ["MBMT", "UMT", "NAGPUR"], "intangles": ["MBMT", "UMT", "ULTRATECH", "VECV"],
                     "propel": ["STAR_CEMENT"], "eim": ["JM_BAXI", "GTI"], "qucev": ["JINDAL_STEEL_CEMENT"]}
FLEET_SIZES = {"ULTRATECH": 70, "MBMT": 57, "UMT": 20, "NAGPUR": 250, "VECV": 65, "STAR_CEMENT": 5,
               "JM_BAXI": 36, "GTI": 30, "JINDAL_STEEL_CEMENT": 25}
TRACKER_SPVS = {"UMT": "UMT", "MBMT": "MBMT", "NAGPUR": "nagpur", "VECV": "VECV",
                "STAR_CEMENT": "STAR_CEMENT", "GTI": "GTI", "JM_BAXI": "JM_BAXI"}
RAW_DUMP = ALL - {"JINDAL_STEEL_CEMENT"}
TWINS_DEFAULTS = {
    "UMT": ("intangles", "UMT"), "ULTRATECH": ("intangles", "ultratech"), "MBMT": ("intangles", "mbmt"),
    **{k: ("eka", "nagpur") for k in ("nagpur", "NAGPUR")},
    **{k: ("propel", "STAR_CEMENT") for k in ("star_cement", "STAR_CEMENT", "starcement", "STARCEMENT")},
    **{k: ("intangles", "vecv") for k in ("vecv", "VECV")},
    **{k: ("eim", "GTI") for k in ("gti", "GTI")},
    **{k: ("eim", "JM_BAXI") for k in ("jm_baxi", "JM_BAXI")},
}
TRACKER_MENU = [("UMT", "intangles", "UMT"), ("MBMT", "intangles", "MBMT"), ("nagpur", "eka", "Nagpur"),
                ("VECV", "intangles", "VECV"), ("STAR_CEMENT", "propel", "STAR CEMENT"),
                ("GTI", "eim", "GTI"), ("JM_BAXI", "eim", "JM BAXI")]


class SnapshotTests(SimpleTestCase):
    def test_battery_health(self):
        m = module("battery.views.battery_health_overview")
        self.assertEqual(set(m.NEW_API_PROJECTS), HEALTH_NEW_API)
        self.assertEqual(set(m.STALE_API_PROJECTS), HEALTH_STALE)
        self.assertEqual(set(m.COMING_SOON_PROJECTS), HEALTH_COMING_SOON)
        self.assertEqual(m.ODOMETER_MIN_BY_PROJECT, {"MBMT": 80000, "UMT": 80000})

    def test_vendor_maps(self):
        soh = module("battery.services.voltrack_api_service").get_soh_vendor
        self.assertEqual({p: soh(p) for p in ALL}, SOH_VENDORS)
        configs = reg.SPV_REGISTRY
        for vendor, projects in TIMESTAMP_VENDORS.items():
            for project in projects:
                self.assertIn(vendor, configs[project].timestamp_vendors or (configs[project].vendor,))
        self.assertEqual(module("vehicle.views.vehicle_alerts")._VENDOR_OVERRIDE, {"ULTRATECH": "iplt"})

    def test_report_coming_soon_lists(self):
        self.assertEqual(set(module("vehicle.views.vehicle_alerts").NO_DATA_PROJECTS), DTC_NO_DATA)
        differential = module("reports.views.voltage_differential_report")
        self.assertEqual(set(differential.CELL_DATA_PROJECTS), CELL_DATA)
        self.assertEqual(set(differential.NO_PACK_C_PROJECTS), PACK_C_MISSING)
        temperature = module("reports.views.temperature_fullday_api")
        self.assertEqual(set(temperature.UNIFIED_PROJECTS), UNIFIED)
        self.assertEqual(set(temperature.RAW_PARSED_PROJECTS), RAW_PARSED)
        self.assertEqual(set(temperature.COMING_SOON_PROJECTS), TEMPERATURE_COMING_SOON)
        voltage = module("reports.views.voltage_fullday_api")
        self.assertEqual(set(voltage.UNIFIED_PROJECTS), UNIFIED)
        self.assertEqual(set(voltage.RAW_PARSED_PROJECTS), RAW_PARSED)

    def test_links_swapping_and_raw_dump(self):
        groups = module("dashboard.context_processors").PROJECT_RENDER_GROUPS
        self.assertEqual(groups["show_iplt_links"], {"ULTRATECH"})
        self.assertEqual(groups["show_globaltracker_links"], TRACKER_LINKS)
        for name in ("battery.views.admin.battery_master", "battery.views.admin.battery_swap_history"):
            self.assertEqual(set(module(name).SWAPPABLE_PROJECTS), SWAPPABLE)
        raw = module("dashboard.services.raw_data_service")
        self.assertEqual({s.upper() for s in raw.SPVS}, RAW_DUMP)

    def test_home_page_lists(self):
        self.assertEqual(set(module("dashboard.views.dashboard").PROJECTS), ALL)
        cache_service = module("dashboard.services.dashboard_cache_service")
        self.assertEqual(set(cache_service.projects), ALL)
        self.assertEqual(cache_service.TOTAL_VEHICLE_COUNTS, FLEET_SIZES)

    def test_live_tracker(self):
        views = module("globaltracker.views")
        self.assertEqual(views.PROJECT_CODE_TO_GLOBAL_TRACKER_SPV, TRACKER_SPVS)
        with self.settings():
            for name in [n for n in dir(settings) if n.startswith("TWINS_") and n.endswith(("_SPV", "_VENDOR"))]:
                delattr(settings, name)     # compare the built-in defaults, not this machine's .env
            self.assertEqual(views._project_to_twins(), TWINS_DEFAULTS)
        vendors = views._tracker_vendor_map()
        for key, vendor in {"NAGPUR": "eka", "nagpur": "eka", "VECV": "intangles", "STAR_CEMENT": "propel",
                            "starcement": "propel", "GTI": "eim", "jm_baxi": "eim", "UMT": "intangles",
                            "MBMT": "intangles"}.items():
            self.assertEqual(vendors[key], vendor, key)
        self.assertEqual([(m["spv"], m["vendor"], m["label"]) for m in views._tracker_menu()], TRACKER_MENU)

    def test_numbers_and_template_rules(self):
        limits = module("alarms.views.over_and_under_voltage").get_voltage_thresholds
        for p in ALL:
            over, under = (675, 565) if p == "STAR_CEMENT" else (700, 614)
            self.assertEqual(limits(p), {"over_threshold": over, "under_threshold": under}, p)
        floors = module("battery.views.battery_health_overview").ODOMETER_MIN_BY_PROJECT
        self.assertEqual(floors, {"MBMT": 80000, "UMT": 80000})


class RegistryMatchesTests(SimpleTestCase):
    """The registry must give the same answers as the lists above before anything reads from it."""

    def where(self, predicate):
        return {spv for spv, c in reg.SPV_REGISTRY.items() if predicate(c)}

    def test_every_project_is_registered(self):
        self.assertEqual(set(reg.SPV_REGISTRY), ALL)

    def test_features(self):
        self.assertEqual(ALL - reg.projects_with("soh"), HEALTH_COMING_SOON)
        self.assertEqual(ALL - reg.projects_with("dtc"), DTC_NO_DATA)
        self.assertEqual(reg.projects_with("cell_voltage"), CELL_DATA)
        self.assertEqual(reg.projects_with("globaltracker"), TRACKER_LINKS)
        self.assertEqual(reg.projects_with("iplt_links"), {"ULTRATECH"})
        self.assertEqual(reg.projects_with("raw_data_dump"), RAW_DUMP)

    def test_flags_and_sources(self):
        self.assertEqual(self.where(lambda c: c.soh_new_api), HEALTH_NEW_API)
        self.assertEqual(self.where(lambda c: c.soh_stale), HEALTH_STALE)
        self.assertEqual(self.where(lambda c: c.missing_pack_c), PACK_C_MISSING)
        self.assertEqual(self.where(lambda c: c.swappable_batteries), SWAPPABLE)
        self.assertEqual(self.where(lambda c: c.confined_site), SWAPPABLE)
        self.assertEqual(self.where(lambda c: c.show_type_length), {"MBMT", "UMT", "NAGPUR", "VECV"})
        self.assertEqual(self.where(lambda c: c.dtc_extra_column), {"NAGPUR"})
        for attr in ("temperature_source", "voltage_source"):
            self.assertEqual(self.where(lambda c: getattr(c, attr) == "unified"), UNIFIED)
            self.assertEqual(self.where(lambda c: getattr(c, attr) == "raw_parsed"), RAW_PARSED)

    def test_vendors_and_numbers(self):
        configs = reg.SPV_REGISTRY
        self.assertEqual({p: c.soh_api_vendor or c.soh_vendor for p, c in configs.items()}, SOH_VENDORS)
        stamps = {}
        for spv, c in configs.items():
            for vendor in c.timestamp_vendors or (c.vendor,):
                stamps.setdefault(vendor, set()).add(spv)
        self.assertEqual(stamps, {v: set(p) for v, p in TIMESTAMP_VENDORS.items()})
        self.assertEqual({p: c.alerts_vendor for p, c in configs.items() if c.alerts_vendor}, {"ULTRATECH": "iplt"})
        self.assertEqual({p: c.fleet_size for p, c in configs.items()}, FLEET_SIZES)
        self.assertEqual({p: c.tracker_spv for p, c in configs.items() if c.tracker_spv}, TRACKER_SPVS)
        self.assertEqual({p for p, c in configs.items() if c.voltage_limits != (700, 614)}, {"STAR_CEMENT"})
        self.assertEqual({p: c.energy_target for p, c in configs.items() if c.energy_target},
                         {"ULTRATECH": 1.7, "MBMT": 1.2, "UMT": 1.2, "NAGPUR": 1.2})
        self.assertEqual({p: c.odometer_floor for p, c in configs.items() if c.odometer_floor},
                         {"MBMT": 80000, "UMT": 80000})

    def test_unknown_names_are_rejected(self):
        self.assertFalse(reg.has_feature("NO_SUCH_PROJECT", "soh"))
        self.assertIsNone(reg.config_for(None))
        with self.assertRaises(ValueError):
            reg.has_feature("MBMT", "typo")
