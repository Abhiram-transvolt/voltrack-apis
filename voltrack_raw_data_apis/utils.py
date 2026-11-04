# pyrefly: ignore [missing-import]
"""
Shared helpers for the raw-data CSV export APIs (unified.location, unified.bms, ...).

Every table-specific file (geo_location_api.py, bms_can_data_api.py, ...) reuses:
  - validate_export_columns()      -> whitelist the caller-supplied column list
  - validate_export_date_range()   -> <= 1 week span, inside the last 3 months
  - start_raw_data_csv_export()    -> fire the Athena query, register the job
  - get_raw_data_job_status()      -> poll job status + hand back CSV download links

Only the router + the per-table params live in the respective files.
"""

import csv
import io
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timedelta
from typing import List, Optional

import boto3
# pyrefly: ignore [missing-import]
from fastapi import HTTPException
# pyrefly: ignore [missing-import]
from openpyxl import Workbook
# pyrefly: ignore [missing-import]
from openpyxl.styles import Alignment, Font, PatternFill

from aws_s3_service import AthenaService
from utils import ist_start_to_epoch_ms, ist_end_to_epoch_ms

# Schema (database) the export tables live in.
EXPORT_SCHEMA = "unified"

# Cache of live table columns, keyed by table name. Athena schema rarely
# changes, so a per-process cache spares every request a metadata query.
_TABLE_COLUMNS_CACHE: dict = {}
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# In-memory job tracking, shared by every raw-data export endpoint
# (use Redis/DB in production). A single status endpoint can serve all
# tables because the job dict carries its own "type".
raw_data_jobs: dict = {}


# ---------------------------------------------------------------------------
# Source-table routing
# ---------------------------------------------------------------------------
# Some (vendor, spv) combinations are only populated in the *_raw_parsed
# tables rather than the merged/translated table. Match keys are the values
# AFTER validation: vendor is lower-case, spv is UPPER-case.
BMS_RAW_PARSED_COMBOS = {
    ("intangles", "ULTRATECH"),
    ("eka", "NAGPUR"),
}


def resolve_bms_table(vendor: Optional[str], spv: Optional[str]) -> str:
    """Pick the unified BMS table to export for this vendor/spv."""
    if vendor and spv and (vendor.lower(), spv.upper()) in BMS_RAW_PARSED_COMBOS:
        return "bms_raw_parsed"
    return "bms"


# location export enriches every row with vcu_odometer, taken from the VCU
# table nearest in time (<= this many ms away). Same key casing as above.
LOCATION_VCU_RAW_PARSED_COMBOS = {
    ("intangles", "ULTRATECH"),
}
VCU_JOIN_WINDOW_MS = 60_000  # +/- 60 seconds


def resolve_location_vcu_table(vendor: Optional[str], spv: Optional[str]) -> str:
    """Pick the unified VCU table to pull vcu_odometer from for this vendor/spv."""
    if vendor and spv and (vendor.lower(), spv.upper()) in LOCATION_VCU_RAW_PARSED_COMBOS:
        return "vcu_raw_parsed"
    return "vcu"

# A single query may span at most this many days ...
MAX_RANGE_DAYS = 7
# ... and the whole range must sit inside this window ending today.
MAX_LOOKBACK_DAYS = 90

PRESIGNED_URL_TTL_SECONDS = 3600  # 1 hour

# Results larger than this are delivered as the plain Athena CSV instead of a
# styled .xlsx (conversion is slow and memory-heavy, and a sheet silently stops
# at 1,048,576 rows; see _get_or_build_styled_xlsx). 8 MB keeps even a
# one-column export (~14 bytes/row) under that row limit.
XLSX_MAX_CSV_BYTES = int(os.getenv("RAW_EXPORT_XLSX_MAX_CSV_BYTES", 8 * 1024 * 1024))

# Header row styling for the .xlsx handed to users: dark background, bold,
# light font, so the header row reads as visually distinct from the data.
HEADER_FILL = PatternFill(start_color="1F2D3D", end_color="1F2D3D", fill_type="solid")
HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_ALIGNMENT = Alignment(horizontal="center", vertical="center")

logger = logging.getLogger("raw_data_export")


def get_s3_client():
    """S3 client for presigning download URLs."""
    return boto3.client(
        "s3",
        region_name=os.getenv("AWS_REGION"),
        aws_access_key_id=os.getenv("ACCESS_KEY"),
        aws_secret_access_key=os.getenv("SECRET_KEY"),
    )


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------
def get_table_columns(table: str, *, refresh: bool = False) -> List[str]:
    """
    Return the live column list for `unified.<table>` straight from Athena's
    information_schema, cached per process. This is the source of truth for
    which columns a caller may request — the static lists in query_columns.py
    drift out of sync with the actual table.
    """
    if not _IDENTIFIER_RE.match(table):
        raise HTTPException(status_code=400, detail=f"Invalid table name: {table}")

    if not refresh and table in _TABLE_COLUMNS_CACHE:
        return _TABLE_COLUMNS_CACHE[table]

    athena = AthenaService()
    rows = athena.execute_query(
        "SELECT column_name FROM information_schema.columns "
        f"WHERE table_schema = '{EXPORT_SCHEMA}' AND table_name = '{table}' "
        "ORDER BY ordinal_position"
    )
    cols = [r["column_name"] for r in rows if r.get("column_name")]
    if cols:
        _TABLE_COLUMNS_CACHE[table] = cols
    return cols


def validate_export_columns(
    columns: Optional[List[str]],
    table: str,
    fallback_columns: Optional[List[str]] = None,
    extra_allowed: Optional[List[str]] = None,
) -> List[str]:
    """
    Whitelist the caller-supplied column list against a table's *live* columns
    (from Athena), falling back to `fallback_columns` only if the metadata
    lookup returns nothing.

    `extra_allowed` names virtual columns that are not on the table itself but
    the endpoint can still produce (e.g. `vcu_odometer` on the location export,
    which is filled in from a join). They are accepted when explicitly asked
    for but are never part of the "all columns" default.

    Accepts repeated params (?columns=a&columns=b) and a single value whose
    names are separated by commas and/or whitespace (?columns=a,b or
    ?columns=a%20b). An empty/omitted list falls back to every column. Unknown
    column names are rejected with a 400 (this is also what keeps the name safe
    to interpolate into the SELECT list).
    """
    allowed_columns = get_table_columns(table) or list(fallback_columns or [])
    if not allowed_columns:
        raise HTTPException(
            status_code=500,
            detail=f"Could not resolve columns for table '{table}'",
        )
    allowed_set = set(allowed_columns) | set(extra_allowed or [])

    if not columns:
        return list(allowed_columns)

    requested: List[str] = []
    for item in columns:
        # split on commas and/or any whitespace, so "a,b", "a b" and "a, b" all work
        requested.extend(part for part in re.split(r"[,\s]+", item.strip()) if part)

    if not requested:
        return list(allowed_columns)

    invalid = [c for c in requested if c not in allowed_set]
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown columns: {', '.join(invalid)}. "
                f"Allowed columns are: {', '.join(allowed_columns)}"
            ),
        )

    # De-dupe while keeping the caller's order.
    seen = set()
    ordered: List[str] = []
    for c in requested:
        if c not in seen:
            seen.add(c)
            ordered.append(c)
    return ordered


def validate_export_date_range(start_date: str, end_date: str) -> None:
    """
    Enforce the export window rules:
      - both dates are YYYY-MM-DD
      - end_date is not before start_date
      - end_date is not in the future
      - the span is at most MAX_RANGE_DAYS (1 week)
      - start_date is no older than MAX_LOOKBACK_DAYS (3 months) from today
    """
    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    if end_dt < start_dt:
        raise HTTPException(
            status_code=400,
            detail="end_date must be greater than or equal to start_date",
        )

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    if end_dt > today:
        raise HTTPException(status_code=400, detail="end_date cannot be in the future")

    if (end_dt - start_dt).days > MAX_RANGE_DAYS:
        raise HTTPException(
            status_code=400,
            detail=f"Date range cannot exceed {MAX_RANGE_DAYS} days per query",
        )

    earliest = today - timedelta(days=MAX_LOOKBACK_DAYS)
    if start_dt < earliest:
        raise HTTPException(
            status_code=400,
            detail=(
                f"start_date cannot be earlier than {earliest.strftime('%Y-%m-%d')}. "
                f"Only the last {MAX_LOOKBACK_DAYS} days can be exported."
            ),
        )


# ---------------------------------------------------------------------------
# Job runner + status
# ---------------------------------------------------------------------------
def _epoch_case(col: str) -> str:
    """gps_time is stored in seconds on some feeds, ms on others; normalise to ms."""
    return (
        f"(CASE WHEN {col} < 1000000000000 THEN {col} * 1000 ELSE {col} END)"
    )


def _gps_time_ist_expr(col: str) -> str:
    """SQL expression converting a gps_time column (secs or ms epoch) to an
    IST 'YYYY-MM-DD HH:MI:SS' string, for a human-readable reference column
    alongside the raw epoch value."""
    epoch_ms = _epoch_case(col)
    return (
        f"date_format(from_unixtime({epoch_ms} / 1000.0) AT TIME ZONE 'Asia/Kolkata', "
        f"'%Y-%m-%d %H:%i:%s')"
    )


def _start_export_job(
    *,
    query: str,
    job_type: str,
    table: str,
    columns: List[str],
    vendor: str,
    spv: Optional[str],
    registration_number: Optional[str],
    start_date: str,
    end_date: str,
) -> dict:
    """
    Shared job lifecycle: pick an S3 output prefix, fire the async Athena
    query (its result is written as a single CSV with a header row), register
    the job in `raw_data_jobs`, and return the caller handle. The SQL itself
    is built by the per-table helpers below.
    """
    athena = AthenaService()

    job_id = str(uuid.uuid4())
    s3_output_bucket = os.getenv(
        "BATCH_EXPORT_BUCKET", os.getenv("ATHENA_OUTPUT_S3").split("/")[2]
    )
    spv_path = spv if spv else "all_spv"
    reg_path = registration_number if registration_number else "all_vehicles"
    s3_output_prefix = (
        f"raw_data_exports/{job_type}/{vendor}/{spv_path}/{reg_path}/{job_id}/"
    )
    output_location = f"s3://{s3_output_bucket}/{s3_output_prefix}"

    response = athena.client.start_query_execution(
        QueryString=query,
        QueryExecutionContext={"Database": athena.database},
        ResultConfiguration={"OutputLocation": output_location},
    )
    execution_id = response["QueryExecutionId"]

    raw_data_jobs[job_id] = {
        "job_id": job_id,
        "type": job_type,
        "table": table,
        "vendor": vendor,
        "spv": spv,
        "registration_number": registration_number,
        "columns": columns,
        "start_date": start_date,
        "end_date": end_date,
        "execution_id": execution_id,
        "status": "RUNNING",
        "output_location": output_location,
        "created_at": datetime.utcnow().isoformat(),
    }

    return {
        "job_id": job_id,
        "status": "RUNNING",
        "format": "csv",
        "message": "Export started. Poll the status endpoint with this job_id to get the download link.",
    }


def start_raw_data_csv_export(
    *,
    table: str,
    job_type: str,
    columns: List[str],
    vendor: str,
    spv: Optional[str],
    start_date: str,
    end_date: str,
    registration_number: Optional[str] = None,
) -> dict:
    """
    Single-table CSV export (used by the BMS endpoint). Builds a plain
    SELECT over one unified table and hands off to `_start_export_job`.
    """
    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)

    where_clauses = [
        f"lower(vendor) = lower('{vendor}')",
        f"{_epoch_case('gps_time')} >= {start_epoch_ms}",
        f"{_epoch_case('gps_time')} < {end_epoch_ms}",
        "gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)",
    ]
    if spv:
        where_clauses.insert(0, f"spv = '{spv}'")
    if registration_number:
        where_clauses.insert(0, f"registration_number = '{registration_number}'")
    where_clause = " AND ".join(where_clauses)

    # Column names are already whitelisted; quote them so reserved words
    # (e.g. "current") stay valid identifiers. gps_time_ist is inserted right
    # after gps_time -- a human-readable IST rendering of that raw epoch value.
    output_columns: List[str] = []
    select_parts: List[str] = []
    for c in columns:
        output_columns.append(c)
        select_parts.append(f'"{c}"')
        if c == "gps_time":
            output_columns.append("gps_time_ist")
            select_parts.append(f'{_gps_time_ist_expr("gps_time")} AS "gps_time_ist"')
    column_sql = ", ".join(select_parts)

    query = f"""
    SELECT {column_sql}
    FROM "unified"."{table}"
    WHERE {where_clause}
    ORDER BY registration_number, gps_time DESC
    """

    return _start_export_job(
        query=query,
        job_type=job_type,
        table=table,
        columns=output_columns,
        vendor=vendor,
        spv=spv,
        registration_number=registration_number,
        start_date=start_date,
        end_date=end_date,
    )


def start_location_csv_export(
    *,
    columns: List[str],
    vendor: str,
    spv: Optional[str],
    start_date: str,
    end_date: str,
    registration_number: Optional[str] = None,
) -> dict:
    """
    Location CSV export. Same as a single-table export of unified.location,
    plus a `vcu_odometer` column pulled from the VCU table (vcu or
    vcu_raw_parsed, by vendor/spv) whose row is nearest in gps_time within a
    +/- 60s window. vcu_odometer is left blank where there is no match.
    """
    vcu_table = resolve_location_vcu_table(vendor, spv)

    start_epoch_ms = ist_start_to_epoch_ms(start_date)
    end_epoch_ms = ist_end_to_epoch_ms(end_date)

    # location rows must carry these for the window dedup + final ordering,
    # even when the caller did not ask for them in the output.
    internal = ["registration_number", "gps_time"]
    cte_cols = list(dict.fromkeys(columns + internal))
    cte_select = ",\n            ".join(f'l."{c}"' for c in cte_cols)

    # Human-readable IST rendering of gps_time, added only when the caller
    # actually asked for gps_time in the output.
    want_gps_time_ist = "gps_time" in columns
    if want_gps_time_ist:
        cte_select += f",\n            {_gps_time_ist_expr('l.gps_time')} AS gps_time_ist"

    where_clauses = [
        f"lower(l.vendor) = lower('{vendor}')",
        f"{_epoch_case('l.gps_time')} >= {start_epoch_ms}",
        f"{_epoch_case('l.gps_time')} < {end_epoch_ms}",
        "l.gps_time <= CAST(to_unixtime(current_timestamp) * 1000 AS BIGINT)",
    ]
    if spv:
        where_clauses.insert(0, f"l.spv = '{spv}'")
    if registration_number:
        where_clauses.insert(0, f"l.registration_number = '{registration_number}'")
    where_clause = " AND ".join(where_clauses)

    out_cols: List[str] = []
    for c in columns:
        out_cols.append(c)
        if c == "gps_time" and want_gps_time_ist:
            out_cols.append("gps_time_ist")
    out_cols.append("vcu_odometer")
    out_select = ", ".join(f'"{c}"' for c in out_cols)

    query = f"""
    WITH joined_data AS (
        SELECT
            {cte_select},
            v.vcu_odometer AS vcu_odometer,
            ROW_NUMBER() OVER (
                PARTITION BY l.registration_number, l.gps_time
                ORDER BY ABS(l.gps_time - v.gps_time)
            ) AS rn
        FROM "unified"."location" l
        LEFT JOIN "unified"."{vcu_table}" v
            ON l.registration_number = v.registration_number
           AND l.spv = v.spv
           AND lower(l.vendor) = lower(v.vendor)
           AND v.gps_time BETWEEN l.gps_time - {VCU_JOIN_WINDOW_MS} AND l.gps_time + {VCU_JOIN_WINDOW_MS}
        WHERE {where_clause}
    )
    SELECT {out_select}
    FROM joined_data
    WHERE rn = 1
    ORDER BY registration_number, gps_time DESC
    """

    return _start_export_job(
        query=query,
        job_type="location",
        table=f"location+{vcu_table}",
        columns=out_cols,
        vendor=vendor,
        spv=spv,
        registration_number=registration_number,
        start_date=start_date,
        end_date=end_date,
    )


def _csv_bytes_to_styled_xlsx_bytes(csv_bytes: bytes) -> bytes:
    """
    Convert an Athena CSV result into an .xlsx workbook with a styled header
    row (dark fill, bold, light font) so it reads as visually distinct from
    the data rows. Data rows are left unstyled.
    """
    text = csv_bytes.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))

    wb = Workbook()
    ws = wb.active

    for row_idx, row in enumerate(reader, start=1):
        ws.append(row)
        if row_idx == 1:
            for cell in ws[row_idx]:
                cell.fill = HEADER_FILL
                cell.font = HEADER_FONT
                cell.alignment = HEADER_ALIGNMENT

    ws.freeze_panes = "A2"
    # Turn on the header dropdown filters over the whole used range, so users
    # can filter/sort by any column without having to enable it themselves.
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _get_or_build_styled_xlsx(job: dict, s3_client, bucket: str, csv_key: str) -> tuple:
    """
    Return (bucket, key, size_bytes) for the styled .xlsx counterpart of the
    Athena CSV result at csv_key, converting and uploading it next to the CSV
    the first time this job is polled, and reusing that key on every later
    poll. Falls back to the original CSV (bucket, csv_key, None) if the
    conversion or upload fails, so a formatting bug never blocks downloads.
    """
    cached = job.get("xlsx_key")
    if cached:
        return bucket, cached, job.get("xlsx_size_bytes")

    # Big dumps are handed over as the Athena CSV as-is. Building a workbook
    # from them takes minutes in-process, which blocks the status poll until
    # the gateway answers 502/timeout, and a sheet cannot hold more than
    # XLSX_MAX_ROWS rows anyway.
    try:
        csv_size = s3_client.head_object(Bucket=bucket, Key=csv_key)["ContentLength"]
    except Exception:
        csv_size = None
    if csv_size is not None and csv_size > XLSX_MAX_CSV_BYTES:
        job["xlsx_skipped"] = True
        return bucket, csv_key, None

    # One conversion per job even if the caller polls (or retries) concurrently.
    with job.setdefault("_xlsx_lock", threading.Lock()):
        cached = job.get("xlsx_key")
        if cached:
            return bucket, cached, job.get("xlsx_size_bytes")
        return _build_and_upload_xlsx(job, s3_client, bucket, csv_key)


def _build_and_upload_xlsx(job: dict, s3_client, bucket: str, csv_key: str) -> tuple:
    try:
        csv_bytes = s3_client.get_object(Bucket=bucket, Key=csv_key)["Body"].read()
        xlsx_bytes = _csv_bytes_to_styled_xlsx_bytes(csv_bytes)
        xlsx_key = re.sub(r"\.csv$", "", csv_key, flags=re.IGNORECASE) + ".xlsx"

        s3_client.put_object(
            Bucket=bucket,
            Key=xlsx_key,
            Body=xlsx_bytes,
            ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        job["xlsx_key"] = xlsx_key
        job["xlsx_size_bytes"] = len(xlsx_bytes)
        return bucket, xlsx_key, len(xlsx_bytes)
    except Exception:
        logger.error("Failed to build styled .xlsx for job %s; falling back to CSV", job.get("job_id"), exc_info=True)
        return bucket, csv_key, None


def get_raw_data_job_status(job_id: str) -> dict:
    """
    Poll an export job. While the Athena query runs, returns its state; once it
    SUCCEEDS, returns a presigned URL to the CSV result (valid 1 hour).
    """
    if job_id not in raw_data_jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = raw_data_jobs[job_id]
    athena = AthenaService()

    try:
        response = athena.client.get_query_execution(QueryExecutionId=job["execution_id"])
        query_execution = response["QueryExecution"]
        status = query_execution["Status"]["State"]
        job["status"] = status

        if status == "SUCCEEDED":
            s3_client = get_s3_client()
            result_path = query_execution["ResultConfiguration"]["OutputLocation"]
            bucket = result_path.split("/")[2]
            csv_key = "/".join(result_path.split("/")[3:])

            out_bucket, out_key, xlsx_size_bytes = _get_or_build_styled_xlsx(
                job, s3_client, bucket, csv_key
            )
            delivered_as_xlsx = out_key != csv_key

            url = s3_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": out_bucket, "Key": out_key},
                ExpiresIn=PRESIGNED_URL_TTL_SECONDS,
            )

            size_bytes = xlsx_size_bytes
            if size_bytes is None:
                try:
                    size_bytes = s3_client.head_object(Bucket=out_bucket, Key=out_key)["ContentLength"]
                except Exception:
                    size_bytes = None

            stats = query_execution.get("Statistics", {})
            return {
                "job_id": job_id,
                "status": status,
                "type": job["type"],
                "table": job.get("table"),
                "vendor": job["vendor"],
                "spv": job.get("spv"),
                "registration_number": job.get("registration_number"),
                "columns": job.get("columns"),
                "start_date": job["start_date"],
                "end_date": job["end_date"],
                "format": "xlsx" if delivered_as_xlsx else "csv",
                "data_scanned_mb": round(
                    stats.get("DataScannedInBytes", 0) / (1024 * 1024), 2
                ),
                "download_urls": [
                    {
                        "file": out_key.split("/")[-1],
                        "size_bytes": size_bytes,
                        "size_mb": round(size_bytes / (1024 * 1024), 2)
                        if size_bytes is not None
                        else None,
                        "download_url": url,
                    }
                ],
                "expires_in": "1 hour",
            }

        if status in ("FAILED", "CANCELLED"):
            reason = query_execution["Status"].get(
                "StateChangeReason", "Unknown error"
            )
            return {"job_id": job_id, "status": status, "error": reason}

        # QUEUED / RUNNING
        return {
            "job_id": job_id,
            "status": status,
            "message": "Export in progress. Please check again in a few moments.",
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check status: {str(e)}")
