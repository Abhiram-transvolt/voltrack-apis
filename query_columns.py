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

MCU_COLUMNS = [
    # Identity & time
    "registration_number",
    "imei",
    "gps_time",
    "event_datetime",
    "vendor",
    "spv",

    # Motor performance
    "motor_speed",
    "actual_motor_torque",
    "actual_motor_percent_torque",
    "torquecommand",

    # Power & energy
    "mcu_high_power_voltage",
    "mcu_high_power_current",
    "mcu_dc_voltage",

    # Thermal health
    "motor_temperature",
    "mcu_temperature",
    "mcu_emi_temperature",
    "traction_motor_coolant_temperature",

    # Distance & usage
    "odo_distance_from_start",
    "total_vehicle_distance",

    # Aux systems (optional)
    "ecompressor_actual_velocity",
    "ecompressor_input_power",
    "speed_of_compressor"
]

VCU_COLUMNS = [
    "registration_number",
    "gps_time",
    "event_datetime",
    "vendor",
    "spv",
    "active",
    "status",

    "total_traction_energy",
    "total_regeneration_energy",
    "distance_to_empty",
    "vcu_bms_charge_flag",
    "vcu_bms_no_of_packs",
    "today_kms",
    "today_movement_time",
    "today_idle_time",
    "today_drive_count",
    "ignition_sense",
    "transmission_selected_gear",

    "accelerator_pedal_position",
    "brake_pedal_position",
    "anti_lock_braking",

    "ambient_air_temperature",
    "pump_temp",
    "pump_speed",
    "pump_voltage",
    "pump_current",
    "coolent_level_sw",
    "oil_pressure_switch2",
    "tcs_thermistor"
]



# Helper functions to get column strings
def get_location_columns():
    """Returns comma-separated location columns"""
    return ",".join(LOCATION_COLUMNS)

def get_bms_columns():
    """Returns comma-separated BMS columns"""
    return ",".join(BMS_COLUMNS)

def get_mcu_columns():
    """Returns comma-separated MCU columns"""
    return ",".join(MCU_COLUMNS)

def get_vcu_columns():
    """Returns comma-separated VCU Core columns"""
    return ",".join(VCU_COLUMNS)    