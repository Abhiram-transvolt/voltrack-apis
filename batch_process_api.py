# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Query, HTTPException, Request
from aws_s3_service import AthenaService
from datetime import datetime
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms
from query_columns import get_location_columns, get_bms_columns, get_mcu_columns, get_vcu_columns, get_mcu_raw_parsed_columns, get_vcu_raw_parsed_columns, get_bms_raw_parsed_columns
from voltrack_job_apis.parameter_validator import validate_query_parameters
import boto3
import os
import uuid
from typing import Dict

router = APIRouter()

# In-memory job tracking (use Redis/DB in production)
batch_jobs: Dict[str, dict] = {}


def get_s3_client():
    """Get S3 client"""
    return boto3.client(
        's3',
        region_name=os.getenv("AWS_REGION"),
        aws_access_key_id=os.getenv("ACCESS_KEY"),
        aws_secret_access_key=os.getenv("SECRET_KEY")
    )


@router.post("/batch/location/export")
def batch_export_location(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all location data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-location-export", provided_params)
    
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/location/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_location_columns()}
        FROM "unified"."location"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "location",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.post("/batch/bms/export")
def batch_export_bms(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all BMS data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-bms-export", provided_params)
    
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/bms/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_bms_columns()}
        FROM "unified"."bms"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "bms",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.post("/batch/mcu/export")
def batch_export_mcu(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all MCU data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-mcu-export", provided_params)
    
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/mcu/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_mcu_columns()}
        FROM "unified"."mcu"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "mcu",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.post("/batch/vcu/export")
def batch_export_vcu(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all VCU data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-vcu-export", provided_params)
    
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/vcu/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
       f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_vcu_columns()}
        FROM "unified"."vcu"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "vcu",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.post("/batch/telemetry/export")
def batch_export_telemetry(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    spv: str = Query(..., description="SPV name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    registration_number: str = Query(default=None, description="Vehicle registration number (optional)")
):
    """
    Export combined telemetry data (Location + BMS + MCU) to S3
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "registration_number": registration_number,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-telemetry-export", provided_params)
    
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not spv or not spv.strip():
        raise HTTPException(status_code=400, detail="spv is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional registration_number if provided
    if registration_number is not None and not registration_number.strip():
        raise HTTPException(status_code=400, detail="registration_number cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    # Validate length
    if registration_number and len(registration_number) > 50:
        raise HTTPException(status_code=400, detail="registration_number exceeds maximum length of 50 characters")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    reg_path = registration_number if registration_number else "all_vehicles"
    s3_output_prefix = f"batch_exports/telemetry/{vendor}/{spv}/{reg_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"l.spv = '{spv}'",
        f"lower(l.vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "l.gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if registration_number:
        where_clauses.insert(0, f"l.registration_number = '{registration_number}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query with joined data
    unload_query = f"""
    UNLOAD (
        WITH joined_data AS (
            SELECT
                l.registration_number,
                l.gps_time,
                l.event_datetime,
                l.latitude,
                l.longitude,
                l.altitude,
                l.head,
                l.speed,
                l.vendor,
                l.spv,

                -- BMS columns
                b.voltage,
                b.current,
                b.soc,
                b.soh,
                b.charger_gun_detected_2,

                -- MCU column
                m.total_vehicle_distance,

                ROW_NUMBER() OVER (
                    PARTITION BY l.registration_number, l.gps_time
                    ORDER BY
                        ABS(l.gps_time - b.gps_time),
                        ABS(l.gps_time - m.gps_time)
                ) AS rn

            FROM unified.location l

            -- BMS join (nearest in time)
            LEFT JOIN unified.bms b
                ON l.registration_number = b.registration_number
               AND l.spv = b.spv
               AND lower(l.vendor) = lower(b.vendor)
               AND b.gps_time BETWEEN l.gps_time - 60000 AND l.gps_time + 60000

            -- MCU join (nearest in time)
            LEFT JOIN unified.mcu m
                ON l.registration_number = m.registration_number
               AND l.spv = m.spv
               AND lower(l.vendor) = lower(m.vendor)
               AND m.gps_time BETWEEN l.gps_time - 60000 AND l.gps_time + 60000

            WHERE {where_clause}
        )
        SELECT
            registration_number,
            gps_time,
            event_datetime,
            latitude,
            longitude,
            altitude,
            head,
            speed,
            vendor,
            spv,
            voltage,
            current,
            soc,
            soh,
            charger_gun_detected_2,
            total_vehicle_distance
        FROM joined_data
        WHERE rn = 1
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "telemetry",
            "vendor": vendor,
            "spv": spv,
            "registration_number": registration_number,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.get("/batch/status/{job_id}")
def get_batch_status(job_id: str):
    """
    Check status of batch export job
    """
    if job_id not in batch_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = batch_jobs[job_id]
    athena = AthenaService()
    
    try:
        # Check Athena query status
        response = athena.client.get_query_execution(
            QueryExecutionId=job["execution_id"]
        )
        
        status = response["QueryExecution"]["Status"]["State"]
        job["status"] = status
        
        if status == "SUCCEEDED":
            # Generate presigned URLs for download (valid for 1 hour)
            s3_client = get_s3_client()
            bucket = job["s3_path"].split('/')[2]
            prefix = '/'.join(job["s3_path"].split('/')[3:])
            
            # List all files (Athena UNLOAD creates files, may not have .parquet extension)
            objects = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
            
            download_urls = []
            if 'Contents' in objects:
                for obj in objects['Contents']:
                    # Skip metadata files, include all data files
                    if not obj['Key'].endswith('/') and not obj['Key'].endswith('.metadata'):
                        url = s3_client.generate_presigned_url(
                            'get_object',
                            Params={'Bucket': bucket, 'Key': obj['Key']},
                            ExpiresIn=3600  # 1 hour
                        )
                        download_urls.append({
                            "file": obj['Key'].split('/')[-1],
                            "size_bytes": obj['Size'],
                            "download_url": url
                        })
            
            return {
                "job_id": job_id,
                "status": status,
                "type": job["type"],
                "vendor": job["vendor"],
                "spv": job.get("spv"),
                "registration_number": job.get("registration_number"),
                "start_date": job["start_date"],
                "end_date": job["end_date"],
                "s3_path": job["s3_path"],
                "download_urls": download_urls,
                "expires_in": "1 hour"
            }
        
        elif status == "FAILED":
            failure_reason = response["QueryExecution"]["Status"].get("StateChangeReason", "Unknown error")
            return {
                "job_id": job_id,
                "status": status,
                "error": failure_reason
            }
        
        else:  # RUNNING or QUEUED
            return {
                "job_id": job_id,
                "status": status,
                "message": "Export in progress. Please check again in a few moments."
            }
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check status: {str(e)}")


@router.get("/batch/jobs")
def list_batch_jobs():
    """
    List all batch export jobs
    """
    return {
        "jobs": list(batch_jobs.values()),
        "total": len(batch_jobs)
    }


@router.get("/batch/download/{job_id}")
def get_download_links(job_id: str):
    """
    Get fresh download links for a completed job (even if URLs expired)
    """
    if job_id not in batch_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = batch_jobs[job_id]
    
    if job["status"] != "SUCCEEDED":
        raise HTTPException(status_code=400, detail=f"Job not completed. Status: {job['status']}")
    
    try:
        s3_client = get_s3_client()
        bucket = job["s3_path"].split('/')[2]
        prefix = '/'.join(job["s3_path"].split('/')[3:])
        
        # List all files
        objects = s3_client.list_objects_v2(Bucket=bucket, Prefix=prefix)
        
        download_urls = []
        if 'Contents' in objects:
            for obj in objects['Contents']:
                if not obj['Key'].endswith('/') and not obj['Key'].endswith('.metadata'):
                    url = s3_client.generate_presigned_url(
                        'get_object',
                        Params={'Bucket': bucket, 'Key': obj['Key']},
                        ExpiresIn=3600
                    )
                    download_urls.append({
                        "file": obj['Key'].split('/')[-1],
                        "size_bytes": obj['Size'],
                        "size_mb": round(obj['Size'] / (1024 * 1024), 2),
                        "download_url": url
                    })
        
        return {
            "job_id": job_id,
            "files_count": len(download_urls),
            "total_size_mb": round(sum(f['size_bytes'] for f in download_urls) / (1024 * 1024), 2),
            "files": download_urls,
            "expires_in": "1 hour"
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate download links: {str(e)}")


@router.post("/batch/mcu_raw_parsed/export")
def batch_export_mcu_raw_parsed(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all MCU raw parsed data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-mcu-raw-parsed-export", provided_params)
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/mcu_raw_parsed/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_mcu_raw_parsed_columns()}
        FROM "unified"."mcu_raw_parsed"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "mcu_raw_parsed",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.post("/batch/vcu_raw_parsed/export")
def batch_export_vcu_raw_parsed(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all VCU raw parsed data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-vcu-raw-parsed-export", provided_params)
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/vcu_raw_parsed/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_vcu_raw_parsed_columns()}
        FROM "unified"."vcu_raw_parsed"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "vcu_raw_parsed",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.post("/batch/bms_raw_parsed/export")
def batch_export_bms_raw_parsed(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date in format YYYY-MM-DD"),
    end_date: str = Query(..., description="End date in format YYYY-MM-DD"),
    spv: str = Query(default=None, description="SPV name (optional)")
):
    """
    Export all BMS raw parsed data for a vendor to S3 (all vehicles)
    Returns job_id to track export status
    """
    # Validate query parameters
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
        }.items() if v is not None
    }
    validate_query_parameters(request, "batch-bms-raw-parsed-export", provided_params)
    # Validate required parameters
    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")
    
    # Validate optional spv parameter if provided
    if spv is not None and not spv.strip():
        raise HTTPException(status_code=400, detail="spv cannot be empty if provided")
    
    # Validate date format
    try:
        datetime.strptime(start_date, '%Y-%m-%d')
        datetime.strptime(end_date, '%Y-%m-%d')
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")
    
    # Validate date range
    start_dt = datetime.strptime(start_date, '%Y-%m-%d')
    end_dt = datetime.strptime(end_date, '%Y-%m-%d')
    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    
    athena = AthenaService()
    
    # Convert dates to epoch
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)
    
    # Generate unique job ID and S3 path
    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv("BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split('/')[2])
    spv_path = spv if spv else "all_spv"
    s3_output_prefix = f"batch_exports/bms_raw_parsed/{vendor}/{spv_path}/{job_id}/"
    
    # Build WHERE clause conditionally
    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) >= {start_epoch_ms}
        """,

        f"""
        (CASE
            WHEN gps_time < 1000000000000
                THEN gps_time * 1000
            ELSE gps_time
        END) < {end_epoch_ms}
        """,
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)"
    ]
    
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    
    where_clause = " AND ".join(where_clauses)
    
    # UNLOAD query to export data to S3 as Parquet
    unload_query = f"""
    UNLOAD (
        SELECT {get_bms_raw_parsed_columns()}
        FROM "unified"."bms_raw_parsed"
        WHERE {where_clause}
        ORDER BY registration_number, gps_time DESC
    )
    TO 's3://{s3_output_bucket}/{s3_output_prefix}'
    WITH (format = 'PARQUET', compression = 'SNAPPY')
    """
    
    try:
        # Start async query execution
        response = athena.client.start_query_execution(
            QueryString=unload_query,
            QueryExecutionContext={"Database": athena.database},
            ResultConfiguration={"OutputLocation": athena.output_location}
        )
        
        execution_id = response["QueryExecutionId"]
        
        # Store job metadata
        batch_jobs[job_id] = {
            "job_id": job_id,
            "type": "bms_raw_parsed",
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
            "execution_id": execution_id,
            "status": "RUNNING",
            "s3_path": f"s3://{s3_output_bucket}/{s3_output_prefix}",
            "created_at": datetime.utcnow().isoformat()
        }
        
        return {
            "job_id": job_id,
            "status": "RUNNING",
            "message": "Export started. Use /batch/status/{job_id} to check progress."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")
