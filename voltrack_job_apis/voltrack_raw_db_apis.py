from .db_connection import raw_db_engine
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms, epoch_to_ist_datetime
from typing import Optional, List, Dict
from fastapi import APIRouter, Query, HTTPException, Request
from datetime import datetime
from sqlalchemy import text
from .parameter_validator import (
    validate_query_parameters,
    validate_registration_number,
    validate_spv_strict,
)

router = APIRouter()


def normalize_vendor(vendor: str) -> str:
    """Normalize vendor name to uppercase. Accepts both lower and upper case."""
    return vendor.lower() if vendor else vendor


def normalize_spv(spv: Optional[str]) -> Optional[str]:
    """Normalize + validate spv against the fixed VALID_SPVS list. Kept under
    its old name since it's the drop-in replacement used at the one call
    site below; validate_spv_strict raises 400 on anything not in the list."""
    return validate_spv_strict(spv)


def _validate_params(
    vendor: str,
    spv: Optional[str],
    registration_number: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str]
):
    """Common validation for all raw parsed data endpoints."""
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    
    if len(vendor) > 100:
        raise HTTPException(status_code=400, detail="vendor exceeds maximum length of 100 characters")
    
    # Also raises if spv isn't one of VALID_SPVS; the return value is
    # discarded here since normalization happens once, centrally, in
    # get_raw_parsed_data() via normalize_spv().
    validate_spv_strict(spv)

    # Also raises on malformed input (wrong length/charset); the return
    # value is discarded here since normalization happens once, centrally,
    # in get_raw_parsed_data().
    validate_registration_number(registration_number)
    
    if start_date:
        try:
            datetime.strptime(start_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="start_date must be in YYYY-MM-DD format")
    
    if end_date:
        try:
            datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="end_date must be in YYYY-MM-DD format")
    
    if start_date and end_date:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        if end_dt < start_dt:
            raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")


def get_raw_parsed_data(
    table_name: str,
    vendor: str,
    spv: Optional[str] = None,
    registration_number: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = 1,
    page_size: int = 100,
    columns: Optional[List[str]] = None
) -> Dict:
    """
    Generic function to fetch data from raw parsed data tables with filters and pagination.
    
    Args:
        table_name: Name of the table to query
        vendor: Vendor name (required)
        spv: SPV filter (optional)
        registration_number: Registration number filter (optional)
        start_date: Start date in IST (YYYY-MM-DD format, optional)
        end_date: End date in IST (YYYY-MM-DD format, optional)
        page: Page number (default: 1)
        page_size: Number of records per page (default: 100)
        columns: List of columns to fetch (optional, defaults to all columns)
    
    Returns:
        Dict with data, pagination info, and total count
    """
    # Normalize vendor and spv to uppercase for case-insensitive matching
    vendor = normalize_vendor(vendor)
    spv = normalize_spv(spv)
    registration_number = validate_registration_number(registration_number)
    
    with raw_db_engine.connect() as connection:
        # First, get total count
        count_query = f"SELECT COUNT(*) FROM {table_name} WHERE vendor = :vendor"
        count_params = {"vendor": vendor}
        
        if spv:
            count_query += " AND spv = :spv"
            count_params["spv"] = spv
        
        if registration_number:
            count_query += " AND registration_number = :registration_number"
            count_params["registration_number"] = registration_number
        
        if start_date:
            start_epoch = ist_start_to_epoch_ms(start_date)
            count_query += " AND gps_time >= :start_epoch"
            count_params["start_epoch"] = start_epoch
        
        if end_date:
            end_epoch = ist_end_to_epoch_ms(end_date)
            count_query += " AND gps_time <= :end_epoch"
            count_params["end_epoch"] = end_epoch
        
        result = connection.execute(text(count_query), count_params)
        total_count = result.scalar()
        
        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total_count + page_size - 1) // page_size  # Ceiling division
        
        # Build query with filters
        column_str = ", ".join(columns) if columns else "*"
        query = f"SELECT {column_str} FROM {table_name} WHERE vendor = :vendor"
        params = {"vendor": vendor}
        
        # Add optional filters
        if spv:
            query += " AND spv = :spv"
            params["spv"] = spv
        
        if registration_number:
            query += " AND registration_number = :registration_number"
            params["registration_number"] = registration_number
        
        # Add date range filters (convert IST to epoch ms)
        if start_date:
            start_epoch = ist_start_to_epoch_ms(start_date)
            query += " AND gps_time >= :start_epoch"
            params["start_epoch"] = start_epoch
        
        if end_date:
            end_epoch = ist_end_to_epoch_ms(end_date)
            query += " AND gps_time <= :end_epoch"
            params["end_epoch"] = end_epoch
        
        query += " ORDER BY gps_time DESC LIMIT :limit OFFSET :offset"
        params["limit"] = page_size
        params["offset"] = offset
        
        result = connection.execute(text(query), params)
        columns = result.keys()
        results = []
        
        for row in result:
            record = dict(zip(columns, row))
            
            # Convert gps_time from epoch ms to IST datetime
            if record.get('gps_time'):
                record['gps_time_ist'] = epoch_to_ist_datetime(record['gps_time'])
            
            results.append(record)
    
    return {
        "data": results,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_count": total_count,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_previous": page > 1
        }
    }


@router.get("/vcu-raw-parsed")
def get_vcu_raw_parsed_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(100, ge=1, le=1000, description="Records per page (1-1000)"),
    columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get VCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 100, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
            "columns": columns,
        }.items() if v is not None
    }
    validate_query_parameters(request, "vcu-raw-parsed", provided_params)
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        result = get_raw_parsed_data(
            table_name="vcu_raw_parsed_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/bms-raw-parsed")
def get_bms_raw_parsed_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)"),
    columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get BMS raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 500, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
            "columns": columns,
        }.items() if v is not None
    }
    validate_query_parameters(request, "bms-raw-parsed", provided_params)
    
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        result = get_raw_parsed_data(
            table_name="bms_raw_parsed_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/mcu-raw-parsed")
def get_mcu_raw_parsed_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)"),
    columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get MCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 500, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
            "columns": columns,
        }.items() if v is not None
    }
    validate_query_parameters(request, "mcu-raw-parsed", provided_params)
    
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        result = get_raw_parsed_data(
            table_name="mcu_raw_parsed_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")

 
@router.get("/mcu-raw")
def get_mcu_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)"),
    # columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get MCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 500, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
        }.items() if v is not None
    }
    validate_query_parameters(request, "mcu-raw", provided_params)
    
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        columns = [
            "registration_number",
            "gps_time",
            "event_datetime",
            "vendor",
            "spv",
            "motor_speed",
            "actual_motor_torque",
            "actual_motor_percent_torque",
            "torquecommand",
            "mcu_high_power_voltage",
            "mcu_high_power_current",
            "mcu_dc_voltage",
            "motor_temperature",
            "mcu_temperature",
            "traction_motor_coolant_temperature",
            "odo_distance_from_start",
            "total_vehicle_distance",
            "ecompressor_actual_velocity",
            "ecompressor_input_power",
            "speed_of_compressor",
            "motor_torque",
        ]
        result = get_raw_parsed_data(
            table_name="mcu_raw_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")


@router.get("/vcu-raw")
def get_vcu_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)"),
    # columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get MCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 500, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
        }.items() if v is not None
    }
    validate_query_parameters(request, "vcu-raw", provided_params)
    
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        columns = [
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
            "tcs_thermistor",
            "abs_offroad_switch_request",
            "ebs_brake_switch",
            "vcu_bms_enable",
            "vcu_bms_insulation_enable",
            "vcu_odometer",
            "vehicle_speed",
        ]
                    
        result = get_raw_parsed_data(
            table_name="vcu_raw_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    
@router.get("/bms-raw")
def get_bms_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)"),
    # columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get MCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 500, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
        }.items() if v is not None
    }
    validate_query_parameters(request, "bms-raw", provided_params)
    
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        columns = [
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
            "c_charging_done",
            "a_fault_rank",
            "a_hvil_monitoring_status",
            "a_max_cell_volt_no",
            "a_min_cell_volt_no",
            "a_pack_ready",
            "b_fault_rank",
            "b_hvil_monitoring_status",
            "b_max_cell_volt_no",
            "b_min_cell_volt_no",
            "b_pack_ready",
            "bcs_compressor_error",
            "bcs_hvil_out",
            "bcs_thermistor1",
            "bcs_thermistor2",
            "bus_bar_temp",
            "ccsa_maxtemp",
            "ccsb_maxtemp",
            "cell_charge_temperature",
            "cell_charge_voltage",
            "cell_discharge_temperature",
            "cell_discharge_voltage",
            "charger_gun_detected_2",
            "charging_time",
            "continous_charging_curr_limit_2",
            "dcdc_input_current",
            "dcdc_input_voltage",
            "dcdc_output_current",
            "dcdc_output_voltage",
            "hves1_current",
            "hves1_highest_cell_temperature",
            "hves1_voltage_level",
            "maxim_peak_charging_curr_2",
            "reserve_2",
            "reserve_3",
        ]
                    
        result = get_raw_parsed_data(
            table_name="bms_raw_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")    
    


@router.get("/location-raw")
def get_location_data_api(
    request: Request,
    vendor: str = Query(..., description="Vendor name (required)"),
    spv: Optional[str] = Query(None, description="SPV filter (optional)"),
    registration_number: Optional[str] = Query(None, description="Vehicle registration number (optional)"),
    start_date: Optional[str] = Query(None, description="Start date in IST (YYYY-MM-DD format, optional)"),
    end_date: Optional[str] = Query(None, description="End date in IST (YYYY-MM-DD format, optional)"),
    page: int = Query(1, ge=1, description="Page number (minimum: 1)"),
    page_size: int = Query(500, ge=1, le=1000, description="Records per page (1-1000)"),
    # columns: Optional[List[str]] = Query(None, description="List of columns to fetch (optional, defaults to all columns)")
):
    """
    Get MCU raw parsed data from database with filters and pagination.
    
    - **vendor** (required): Vendor name
    - **spv** (optional): SPV filter
    - **registration_number** (optional): Vehicle registration number
    - **start_date** (optional): Start date in IST (YYYY-MM-DD)
    - **end_date** (optional): End date in IST (YYYY-MM-DD)
    - **page**: Page number (default: 1)
    - **page_size**: Records per page (default: 500, max: 1000)
    - **columns** (optional): List of columns to fetch (defaults to all columns)
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "page": page,
            "page_size": page_size,
        }.items() if v is not None
    }
    validate_query_parameters(request, "location-raw", provided_params)
    
    _validate_params(vendor, spv, registration_number, start_date, end_date)
    
    try:
        columns = [
            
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
            "odometer",
            "vehicle_status",
            "vehicle_mode",
            "ignition_status",
            "accuracy_level",
            "address",
            "device_id",
            "firmware_version",
            "gprs_time",
            "gps_dist_from_start",
            "gps_signal",
            "gsm_signal_strength",
            "internal_battery_voltage",
            "main_power_status",
            "satellites",
            "tamper_alert",
            "tcu_mode",
            "vehicle_speed_obd",
        ]
       
                    
        result = get_raw_parsed_data(
            table_name="location_raw_data",
            vendor=vendor,
            spv=spv,
            registration_number=registration_number,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
            columns=columns
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")