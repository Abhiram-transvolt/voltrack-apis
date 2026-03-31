"""
battery/config.py
─────────────────
All static configuration for the Battery Temperature vs SOC view.
Import from here instead of defining constants inline in views.
"""

from zoneinfo import ZoneInfo

# ── Timezone ───────────────────────────────────────────────────────────────────

IST = ZoneInfo("Asia/Kolkata")


# ── API routing ────────────────────────────────────────────────────────────────
#  BMS Raw Parsed  →  intangles/ULTRATECH  +  eka/NAGPUR
#  BMS             →  intangles/MBMT, intangles/UMT  (and any other intangles)
# ──────────────────────────────────────────────────────────────────────────────

BMS_RAW_PARSED_SPV: set[str] = {"ULTRATECH", "NAGPUR"}   # uppercase SPV names
BMS_SPV:            set[str] = {"MBMT", "UMT", "VECV"}   # uppercase SPV names - VECV uses /bms endpoint


# ── Column sets per API + vendor ───────────────────────────────────────────────

_COMMON_TIME_COLS = [
    "registration_number", "vendor", "spv",
    "gps_time", "event_datetime",
]

# /raw-parsed/bms-raw-parsed  — intangles/ULTRATECH
BMS_RAW_INTANGLES_COLS: list[str] = _COMMON_TIME_COLS + [
    "soc", "soh",
    "temperature_highest", "temperature_lowest",
    "voltage", "current",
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

# /bms  — intangles/MBMT, intangles/UMT, intangles/VECV
BMS_INTANGLES_COLS: list[str] = _COMMON_TIME_COLS + [
    "soc",
    "a_battery_pack_soc",     "b_battery_pack_soc",
    "a_cell_temperature_highest", "a_cell_temperature_lowest",
    "b_cell_temperature_highest", "b_cell_temperature_lowest",
    "a_battery_pack_voltage", "b_battery_pack_voltage",
    "a_battery_pack_current", "b_battery_pack_current",
    "hves1_voltage_level",    "hves1_current",
    "hves1_highest_cell_temperature",
    "soh",
]


# ── Field mappings — first non-None wins (except temp which uses max/min) ──────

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
            "hves1_highest_cell_temperature",
            "a_cell_temperature_highest",
            "b_cell_temperature_highest",
        ],
        "temp_lowest": [
            "temperature_lowest",
            "a_cell_temperature_lowest",
            "b_cell_temperature_lowest",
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


# ── Temperature thresholds ─────────────────────────────────────────────────────

TEMP_THRESHOLDS: dict[str, int] = {
    "critical": 40,
    "hot":      35,
    "warm":     30,
}

OVERHEAT_THRESHOLD: int = TEMP_THRESHOLDS["critical"]  # °C; used for overheat span detection


# ── API request timeout ────────────────────────────────────────────────────────

API_TIMEOUT_SECONDS: int = 30