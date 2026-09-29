# pyrefly: ignore [missing-import]
"""
CSV export API for the unified.bms table.

Same contract as the location export (geo_location_api.py): caller picks the
columns and a date range (<= 1 week, inside the last 3 months), gets a job_id,
and polls the status endpoint for the CSV link. All shared logic lives in
voltrack_raw_data_apis/utils.py.
"""

# pyrefly: ignore [missing-import]
from fastapi import APIRouter, Query, HTTPException, Request
from typing import List, Optional

from query_columns import BMS_COLUMNS, BMS_RAW_PARSED_COLUMNS
from voltrack_job_apis.parameter_validator import (
    validate_query_parameters,
    validate_vendor_strict as validate_vendor,
    validate_spv_strict as validate_spv,
    validate_registration_number,
)
from voltrack_raw_data_apis.utils import (
    validate_export_columns,
    validate_export_date_range,
    start_raw_data_csv_export,
    get_raw_data_job_status,
    resolve_bms_table,
)

router = APIRouter()

# Fallback column lists per source table, used only if Athena's live schema
# lookup comes back empty.
_BMS_FALLBACK_COLUMNS = {
    "bms": BMS_COLUMNS,
    "bms_raw_parsed": BMS_RAW_PARSED_COLUMNS,
}


@router.post("/raw-data/bms/export")
def export_bms_csv(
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
        description="Columns to include. Repeat the param or comma-separate. Defaults to all bms columns.",
    ),
):
    """
    Start a CSV export of unified.bms for a vendor. Exports the full fleet
    unless registration_number is given, in which case only that vehicle.
    Returns a job_id to poll via /raw-data/bms/export/status/{job_id}.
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
    validate_query_parameters(request, "raw-data-bms-export", provided_params)

    if not vendor or not vendor.strip():
        raise HTTPException(status_code=400, detail="vendor is required and cannot be empty")
    if not start_date or not start_date.strip():
        raise HTTPException(status_code=400, detail="start_date is required and cannot be empty")
    if not end_date or not end_date.strip():
        raise HTTPException(status_code=400, detail="end_date is required and cannot be empty")

    vendor = validate_vendor(vendor)
    spv = validate_spv(spv)
    registration_number = validate_registration_number(registration_number)

    # Route to bms_raw_parsed for the vendor/spv combos that only land there.
    table = resolve_bms_table(vendor, spv)

    selected_columns = validate_export_columns(
        columns, table, _BMS_FALLBACK_COLUMNS[table]
    )
    validate_export_date_range(start_date, end_date)

    try:
        return start_raw_data_csv_export(
            table=table,
            job_type="bms",
            columns=selected_columns,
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


@router.get("/raw-data/bms/export/status/{job_id}")
def bms_export_status(job_id: str):
    """Poll a bms export job and, once ready, get the CSV download link."""
    return get_raw_data_job_status(job_id)
