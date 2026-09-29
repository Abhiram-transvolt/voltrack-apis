# pyrefly: ignore [missing-import]
"""
CSV export API for the unified.location table.

Caller picks the columns and a date range (<= 1 week, inside the last
3 months). Returns a job_id; poll the status endpoint for the CSV link.
All shared logic lives in voltrack_raw_data_apis/utils.py.
"""

# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Query, HTTPException, Request
from typing import List, Optional

from query_columns import LOCATION_COLUMNS
from voltrack_job_apis.parameter_validator import (
    validate_query_parameters,
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_registration_number,
)
from voltrack_raw_data_apis.utils import (
    validate_export_columns,
    validate_export_date_range,
    start_location_csv_export,
    start_raw_data_csv_export,
    get_raw_data_job_status,
)

# Virtual column on this endpoint only: not a unified.location column, filled in
# from the VCU table via a join. Asking for it is what turns the join on.
VCU_ODOMETER_COLUMN = "vcu_odometer"

router = APIRouter()


@router.post("/raw-data/location/export")
def export_location_csv(
    request: Request,
    vendor: str = Query(..., description="Vendor name"),
    start_date: str = Query(..., description="Start date YYYY-MM-DD (within the last 3 months)"),
    end_date: str = Query(..., description="End date YYYY-MM-DD (at most 1 week after start_date)"),
    spv: str = Query(default=None, description="SPV name (optional)"),
    registration_number: str = Query(
        default=None,
        description="Vehicle registration number (optional). Omit for the full fleet.",
    ),
    columns: Optional[List[str]] = Query(
        default=None,
        description="Columns to include. Repeat the param or comma-separate. Defaults to all location columns.",
    ),
):
    """
    Start a CSV export of unified.location for a vendor. Exports the full fleet
    unless registration_number is given, in which case only that vehicle.

    Add "vcu_odometer" to `columns` to also get that value, joined from the VCU
    table (vcu or vcu_raw_parsed, by vendor/spv) nearest in time within +/- 60s
    and left blank where no VCU row matches. If vcu_odometer is not requested
    the VCU join is skipped entirely (plain, faster single-table export).
    Returns a job_id to poll via /raw-data/location/export/status/{job_id}.
    """
    provided_params = {
        k: v for k, v in {
            "vendor": vendor,
            "start_date": start_date,
            "end_date": end_date,
            "spv": spv,
            "registration_number": registration_number,
            "columns": columns,
        }.items() if v is not None
    }
    validate_query_parameters(request, "raw-data-location-export", provided_params)

    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")

    vendor = validate_vendor(vendor)
    spv = validate_spv(spv)
    registration_number = validate_registration_number(registration_number)

    selected_columns = validate_export_columns(
        columns, "location", LOCATION_COLUMNS, extra_allowed=[VCU_ODOMETER_COLUMN]
    )
    validate_export_date_range(start_date, end_date)

    want_vcu_odometer = VCU_ODOMETER_COLUMN in selected_columns
    location_columns = [c for c in selected_columns if c != VCU_ODOMETER_COLUMN]

    try:
        if want_vcu_odometer:
            return start_location_csv_export(
                columns=location_columns,
                vendor=vendor,
                spv=spv,
                start_date=start_date,
                end_date=end_date,
                registration_number=registration_number,
            )
        # No vcu_odometer requested -> plain single-table export, no VCU join.
        return start_raw_data_csv_export(
            table="location",
            job_type="location",
            columns=location_columns,
            vendor=vendor,
            spv=spv,
            start_date=start_date,
            end_date=end_date,
            registration_number=registration_number,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start export: {str(e)}")


@router.get("/raw-data/location/export/status/{job_id}")
def location_export_status(job_id: str):
    """Poll a location export job and, once ready, get the CSV download link."""
    return get_raw_data_job_status(job_id)
