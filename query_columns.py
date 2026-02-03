"""
Column definitions for database queries
"""

# Location table columns
LOCATION_COLUMNS = [
    "registration_number",
    "gps_time",
    "event_datetime",
    "latitude",
    "longitude",
    "altitude",
    "head",
    "speed",
    "vendor",
    "spv",
    "imei",
    "odometer",
    "vehicle_status",
    "vehicle_mode",
    "ignition_status"
]


# BMS table columns
BMS_COLUMNS = [
    "registration_number",
    "imei",
    "gps_time",
    "event_datetime",
    "vendor",
    "spv",


    "soc",
    "soh",
    "vehiclebattery",
    "vehicle_battery_voltage",
    "voltage",
    "current",
    "charging_status_2",
    "charging_complete_2",
    "charge_cycles",


    "a_battery_pack_soc",
    "b_battery_pack_soc",
    "c_battery_pack_soc",
    "soh_a_battery",
    "soh_b_battery",
    "soh_c_battery",
    "a_kwh_remain",
    "b_kwh_remain",
    "c_kwh_remain",

    "a_battery_pack_current",
    "b_battery_pack_current",
    "c_battery_pack_current",
    "a_battery_pack_voltage",
    "b_battery_pack_voltage",
    "c_battery_pack_voltage",

    "min_cell_voltage",
    "max_cell_voltage",
    "min_cell_voltage_no",
    "max_cell_voltage_no",
    "a_max_cell_volt",
    "a_min_cell_volt",
    "b_max_cell_volt",
    "b_min_cell_volt",
    "c_max_cell_volt",
    "c_min_cell_volt",

    "battery_temperature",
    "cell_temperature_highest",
    "cell_temperature_lowest",
    "a_cell_temperature_highest",
    "a_cell_temperature_lowest",
    "b_cell_temperature_highest",
    "b_cell_temperature_lowest",
    "c_cell_temperature_highest",
    "c_cell_temperature_lowest",
    "a_charging_done",
    "b_charging_done",
    "c_charging_done"
]


# Helper functions to get column strings
def get_location_columns():
    """Returns comma-separated location columns"""
    return ",".join(LOCATION_COLUMNS)

def get_bms_columns():
    """Returns comma-separated BMS columns"""
    return ",".join(BMS_COLUMNS)
