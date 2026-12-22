MANDATORY_RAW_DATA_COLUMNS = [
    "registration_number",
    "gps_time",
    "spv",
]


def resolve_spv_columns(mapping: dict, spv: str) -> list[str] | None:
    """
    Look up an SPV-keyed column mapping (``BMS_CAN_RAW_DATA_COLUMNS``,
    ``LIVE_24_HRS_*_DATA_COLUMNS``) and return its columns with the
    ``MANDATORY_RAW_DATA_COLUMNS`` in front (list them once, there -- not per SPV). A key may bundle several SPVs that share a
    column set (e.g. ``"MBMT,UMT"``, ``"GTI,JM_BAXI"``) — this splits on comma
    and matches case-insensitively. Returns None if the SPV has no entry.
    """
    want = (spv or "").strip().upper()
    if not want:
        return None
    for key, cols in mapping.items():
        if want in {k.strip().upper() for k in key.split(",")}:
            # The mandatory columns lead every SPV's list, so the mappings below don't repeat them.
            return list(dict.fromkeys([*MANDATORY_RAW_DATA_COLUMNS, *cols]))
    # A project added from the Onboard Project screen borrows the columns of an existing one.
    from dashboard import spv_registry
    config = spv_registry.config_for(want)
    like = (config.raw_columns_like or "").strip().upper() if config else ""
    if like and like != want:
        return resolve_spv_columns(mapping, like)
    return None


def projects_with_columns():
    """Project keys that have their own raw data columns (the ones another project can copy)."""
    return {name.strip().upper() for key in BMS_CAN_RAW_DATA_COLUMNS for name in key.split(",")}

BMS_CAN_RAW_DATA_COLUMNS = {
    "NAGPUR": [
        "a_battery_pack_current",
        "a_battery_pack_voltage",
        "a_battery_pack_soc",
        "a_max_cell_volt",
        "a_min_cell_volt",
        "a_cell_temperature_highest",
        "a_cell_temperature_lowest",
        "soh_a_battery",
        "b_battery_pack_current",
        "b_battery_pack_voltage",
        "b_battery_pack_soc",
        "b_max_cell_volt",
        "b_min_cell_volt",
        "b_cell_temperature_highest",
        "b_cell_temperature_lowest",
        "soh_b_battery",
        "c_battery_pack_current",
        "c_battery_pack_voltage",
        "c_battery_pack_soc",
        "c_max_cell_volt",
        "c_min_cell_volt",
        "c_cell_temperature_highest",
        "c_cell_temperature_lowest",
        "soh_c_battery",
        "charging_status_2",
        "charger_gun_detected_2",
        "charging_status_1",
        "charger_gun_detected_1",
        "a_coolant_temp_in",
        "b_coolant_temp_in",
        "c_coolant_temp_in",
        "a_coolant_temp_out",
        "b_coolant_temp_out",
        "c_coolant_temp_out",
        "charging_current_1",
        "charging_current_2",
        "charger_voltage_1",
        "hvil_monitoring_status",
    ],

    "ULTRATECH": [
        "voltage",
        "current",
        "soc",
        "soh",
        "battery_operating_state",
        "charger_enabled",
        "hv_power_on_completed",
        "min_cell_voltage",
        "max_cell_voltage",
        "min_cell_voltage_number",
        "max_cell_voltage_number",
        "min_cell_voltage_subsystem_number",
        "max_cell_voltage_subsystem_number",
        "temperature_lowest",
        "temperature_highest",
        "temperature_lowest_probe_number",
        "temperature_highest_probe_number",
        "temperature_lowest_subsystem_number",
        "temperature_highest_subsystem_number",
        "subsystem_voltage",
        "subsystem_number",
        "subsystem_total_number",
        "subsystem_current",
        "charging_state",
    ],
"MBMT,UMT":[
    "a_battery_pack_current",
    "a_battery_pack_soc",
    "a_battery_pack_voltage",
    "a_cell_temperature_highest",
    "a_cell_temperature_lowest",
    "a_charging_done",
    "a_hvil_monitoring_status",
    "a_max_cell_volt",
    "a_min_cell_volt",
    "b_battery_pack_current",
    "b_battery_pack_soc",
    "b_battery_pack_voltage",
    "b_cell_temperature_highest",
    "b_cell_temperature_lowest",
    "b_charging_done",
    "b_hvil_monitoring_status",
    "b_max_cell_volt",
    "b_min_cell_volt",
    "bcs_compressor_input_current",
    "bcs_compressor_input_power",
    "bcs_compressor_input_voltage",
    "bcs_hvil_out",
    "bus_bar_temp",
    "charger_gun_detected_2",
    "charging_complete_2",
    "charging_status_2",
    "dcdc_input_current",
    "dcdc_input_voltage",
    "dcdc_output_current",
    "hves1_current",
    "hves1_highest_cell_temperature",
    "hves1_voltage_level",
    "soc",
    "soh_a_battery",
    "soh_b_battery"
],
"VECV":[
    "charging_status",
    "charging_time",
    "demand_charging_current",
    "hv_auxilary_power_consumption",
    "hves1_highest_cell_temperature",
    "hves1_voltage_level",
    "max_cell_voltage",
    "min_cell_voltage",
    "regeneration_power",
    "reserve_mode_soc",
    "soc"
],

"STAR_CEMENT":[
    "bms_status",
    "cell_charge_temperature",
    "cell_charge_voltage",
    "cell_discharge_temperature",
    "cell_discharge_voltage",
    "cell_temperature_highest",
    "cell_temperature_lowest",
    "charger_gun_detected",
    "charging_status",
    "current",
    "dcdc_output_voltage",
    "max_cell_voltage",
    "min_cell_voltage",
    "outlet_water_temperature",
    "soc",
    "soh",
    "thermal_management_mode",
    "voltage"
],
"GTI,JM_BAXI":[
    "avg_cell_volt",
    "battery_id",
    "cell_temperature_highest",
    "cell_temperature_lowest",
    "current",
    "soc",
    "voltage"
]
}

GEOLOACTION_RAW_DATA_COLUMNS = [
    "registration_number",
    "gps_time",
    "latitude",
    "longitude",
    "altitude",
    "head",
    "speed",
    "ignition_status",
    "trip_kms",
    "key_state",
    "vcu_odometer",
]


LIVE_24_HRS_BMS_DATA_COLUMNS = {
    "ULTRATECH":[
    "temperature_lowest_subsystem_number",
    "battery_operating_state",
    "temperature_highest_probe_number",
    "soh",
    "temperature_lowest",
    "soc",
    "temperature_lowest_probe_number",
    "current",
    "temperature_highest_subsystem_number",
    "temperature_highest",
    "voltage"
],
    "MBMT,UMT":[
    "b_pack_ready",
    "a_cell_temperature_lowest",
    "charger_gun_detected_2",
    "a_charging_done",
    "b_cell_temperature_highest",
    "b_battery_pack_current",
    "a_pack_ready",
    "b_cell_temperature_lowest",
    "b_battery_pack_voltage",
    "a_battery_pack_current",
    "a_cell_temperature_highest",
    "a_battery_pack_voltage",
    "b_charging_done"
],
"NAGPUR":[
    "a_max_cell_volt",
    "b_min_cell_volt",
    "c_max_cell_volt",
    "b_battery_pack_soc",
    "c_cell_temperature_lowest",
    "charging_status_1",
    "charger_gun_detected_2",
    "b_cell_temperature_highest",
    "a_battery_pack_voltage",
    "charging_status_2",
    "charger_gun_detected_1",
    "b_battery_pack_voltage",
    "a_cell_temperature_highest",
    "b_max_cell_volt",
    "b_cell_temperature_lowest",
    "a_min_cell_volt",
    "soh_b_battery",
    "a_cell_temperature_lowest",
    "soh_a_battery",
    "c_battery_pack_current",
    "c_battery_pack_soc",
    "c_min_cell_volt",
    "c_cell_temperature_highest",
    "b_battery_pack_current",
    "a_battery_pack_soc",
    "soh_c_battery",
    "c_battery_pack_voltage",
    "a_battery_pack_current"
],
"VECV":[
    "max_cell_voltage",
    "min_cell_voltage",
    "hves1_highest_cell_temperature",
    "hves1_voltage_level"
],
"STAR_CEMENT": [
    "motor_temperature",
    "min_cell_volt",
    "current",
    "cell_temperature_lowest",
    "vcu_mode",
    "mcu_temperature",
    "cell_discharge_voltage",
    "charger_gun_detected",
    "motor_speed",
    "charging_status",
    "dc_dc_output_voltage",
    "cell_temperature_highest",
    "voltage",
    "mcu_dc_voltage",
    "soc",
    "soh",
    "max_cell_volt",
    "cell_discharge_temperature",
    "vehicle_speed_obd"
],
"JM_BAXI,GTI":[
    "voltage",
    "motor_temperature",
    "motor_speed",
    "motor_torque",
    "current",
    "cell_temperature_highest",
    "cell_temperature_lowest",
    "soc",
    "vehicle_speed"
],}


LIVE_24_HRS_GEOLOCATION_DATA_COLUMNS = {
    "ULTRATECH": [
    "speed",
    "latitude",
    "head",
    "accuracy_level",
    "satellites",
    "longitude",
    "altitude",
    "vcu_odometer",
    "soc",
    "gps_time_obd"
],
"GTI,JM_BAXI":[
    "altitude",
    "speed",
    "latitude",
    "heading",
    "longitude",
    "odometer",
],
"STAR_CEMENT":[
    "odometer",
    "latitude",
    "longitude",
    "trip_kms",
    "ignition_status",
    "speed",
],
"VECV":[
    "accuracy_level",
    "satellites",
    "longitude",
    "altitude",
    "speed",
    "head",
    "latitude"
],
"NAGPUR":[
    "main_power_status",
    "latitude",
    "ignition_status",
    "odometer",
    "longitude",
    "head",
    "gps_signal",
    "speed"
],
"MBMT,UMT":[
    "satellites",
    "speed",
    "altitude",
    "accuracy_level",
    "latitude",
    "longitude",
    "head",
    "b_battery_pack_soc",
    "soc",
    "a_battery_pack_soc",
    "gps_time_obd"
],

}