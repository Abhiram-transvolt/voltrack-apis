"""
battery/config/config.py
────────────────────────
Single home for the Battery Temp vs SOC column lists and field maps. The view imports
from here; do not copy these into views.

Which API and TWINS slug an SPV uses is NOT defined here: see dashboard/spv_registry.py.
"""

from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


# ── Column sets per API + vendor ───────────────────────────────────────────────

_COMMON_TIME_COLS = [
    "registration_number", "vendor", "spv",
    "gps_time", "event_datetime",
]

# /raw-parsed/bms-raw-parsed  — intangles/ULTRATECH
# This table has no cell_temperature_highest/lowest: asking for them fails the whole
# request (Athena COLUMN_NOT_FOUND -> HTTP 500) for every date.
BMS_RAW_INTANGLES_COLS: list[str] = _COMMON_TIME_COLS + [
    "soc", "soh",
    "temperature_highest", "temperature_lowest",
    "voltage", "current",
    # Pack-level temps — fetch all so max_val can pick the true hottest
    "a_cell_temperature_highest", "b_cell_temperature_highest", "c_cell_temperature_highest",
    "a_cell_temperature_lowest",  "b_cell_temperature_lowest",  "c_cell_temperature_lowest",
]

# /raw-parsed/bms-raw-parsed  — eka/NAGPUR
BMS_RAW_EKA_COLS: list[str] = _COMMON_TIME_COLS + [
    "c_battery_pack_soc",     "b_battery_pack_soc",     "a_battery_pack_soc",
    "c_cell_temperature_highest", "b_cell_temperature_highest", "a_cell_temperature_highest",
    "c_cell_temperature_lowest",  "b_cell_temperature_lowest",  "a_cell_temperature_lowest",
    "c_battery_pack_voltage", "b_battery_pack_voltage", "a_battery_pack_voltage",
    "c_battery_pack_current", "b_battery_pack_current", "a_battery_pack_current",
    "soh_c_battery",          "soh_b_battery",          "soh_a_battery",
]

# /bms/updated  — intangles (MBMT, UMT, VECV)
# The intangles table is not known to have plain `voltage` / `current` columns, and a column
# the table lacks fails the whole request (COLUMN_NOT_FOUND -> HTTP 500), so they are only
# requested for the vendors that report them (BMS_TOTAL_VI_COLS below).
BMS_INTANGLES_COLS: list[str] = _COMMON_TIME_COLS + [
    "soc",
    "cell_temperature_highest", "cell_temperature_lowest",
    "a_battery_pack_soc",     "b_battery_pack_soc",
    "a_cell_temperature_highest", "a_cell_temperature_lowest",
    "b_cell_temperature_highest", "b_cell_temperature_lowest",
    "c_cell_temperature_highest", "c_cell_temperature_lowest",
    "a_battery_pack_voltage", "b_battery_pack_voltage",
    "a_battery_pack_current", "b_battery_pack_current",
    "hves1_voltage_level",    "hves1_current",
    "hves1_highest_cell_temperature",
    "soh",
]

# /bms/updated  — eim (JM_BAXI, GTI) and propel (STAR_CEMENT) report total-pack `voltage` /
# `current`. The API returns only the columns requested, so leaving them out made these
# vehicles look like they had no V/A data.
BMS_TOTAL_VI_VENDORS = frozenset({"eim", "propel"})
BMS_TOTAL_VI_COLS: list[str] = BMS_INTANGLES_COLS + ["voltage", "current"]


def columns_for(api_key: str, vendor: str) -> list[str]:
    if api_key == "bms_raw_parsed":
        return BMS_RAW_EKA_COLS if vendor == "eka" else BMS_RAW_INTANGLES_COLS
    return BMS_TOTAL_VI_COLS if vendor in BMS_TOTAL_VI_VENDORS else BMS_INTANGLES_COLS


# ── Field mappings — temp uses max/min across ALL pack fields ──────────────────
# Vendors without their own entry (propel, eim) use the "intangles" map.

VENDOR_FIELD_MAP: dict[str, dict[str, list[str]]] = {
    "eka": {
        "temp_highest": ["c_cell_temperature_highest", "b_cell_temperature_highest", "a_cell_temperature_highest"],
        "temp_lowest":  ["c_cell_temperature_lowest",  "b_cell_temperature_lowest",  "a_cell_temperature_lowest"],
        "soc":          ["c_battery_pack_soc", "b_battery_pack_soc", "a_battery_pack_soc"],
        "voltage":      ["c_battery_pack_voltage", "b_battery_pack_voltage", "a_battery_pack_voltage"],
        "current":      ["c_battery_pack_current", "b_battery_pack_current", "a_battery_pack_current"],
        "soh":          ["soh_c_battery", "soh_b_battery", "soh_a_battery"],
    },
    "intangles": {
        "temp_highest": [
            "temperature_highest",
            "cell_temperature_highest",     # gti / jm_baxi / eim
            "hves1_highest_cell_temperature",
            "a_cell_temperature_highest",
            "b_cell_temperature_highest",
            "c_cell_temperature_highest",
        ],
        "temp_lowest": [
            "temperature_lowest",
            "cell_temperature_lowest",      # gti / jm_baxi / eim
            "a_cell_temperature_lowest",
            "b_cell_temperature_lowest",
            "c_cell_temperature_lowest",
        ],
        "soc": [
            "soc",
            "a_battery_pack_soc",
            "b_battery_pack_soc",
        ],
        "voltage": [
            "voltage",
            "hves1_voltage_level",
            "a_battery_pack_voltage",
            "b_battery_pack_voltage",
        ],
        "current": [
            "current",
            "hves1_current",
            "a_battery_pack_current",
            "b_battery_pack_current",
        ],
        "soh": ["soh"],
    },
}


# ── Pack-level field mapping ────────────────────────────────────────────────────
# Per-pack temp / SOC / voltage / current column names, keyed by vendor.

PACK_FIELD_MAP: dict[str, dict] = {
    "eka": {
        "packs": ["A", "B", "C"],
        "temp": {
            "A": "a_cell_temperature_highest",
            "B": "b_cell_temperature_highest",
            "C": "c_cell_temperature_highest",
        },
        "soc": {
            "A": "a_battery_pack_soc",
            "B": "b_battery_pack_soc",
            "C": "c_battery_pack_soc",
        },
        "voltage": {
            "A": "a_battery_pack_voltage",
            "B": "b_battery_pack_voltage",
            "C": "c_battery_pack_voltage",
        },
        "current": {
            "A": "a_battery_pack_current",
            "B": "b_battery_pack_current",
            "C": "c_battery_pack_current",
        },
    },
    "intangles": {
        "packs": ["A", "B", "C"],
        "temp": {
            "A": "a_cell_temperature_highest",
            "B": "b_cell_temperature_highest",
            "C": "c_cell_temperature_highest",
        },
        "soc": {
            "A": "a_battery_pack_soc",
            "B": "b_battery_pack_soc",
            # Pack C SOC not available for intangles
        },
        "voltage": {
            "A": "a_battery_pack_voltage",
            "B": "b_battery_pack_voltage",
        },
        "current": {
            "A": "a_battery_pack_current",
            "B": "b_battery_pack_current",
        },
    },
}


# ── Temperature thresholds ─────────────────────────────────────────────────────

TEMP_THRESHOLDS: dict[str, int] = {
    "critical": 40,
    "hot":      35,
    "warm":     30,
}

OVERHEAT_THRESHOLD: int = TEMP_THRESHOLDS["critical"]  # °C; used for overheat span detection


# ── API request timeout ────────────────────────────────────────────────────────

API_TIMEOUT_SECONDS: int = 30
