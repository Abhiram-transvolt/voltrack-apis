"""
Raw Data Dump — "24 Hrs Live Data" source.

Pulls the last day (or a user-chosen window) of telemetry straight from the
TWINS API and builds a ready-to-download Excel:

    /fetch_points   -> geolocation points   (GET, JSON)
    /fetch_obd      -> BMS / OBD points     (GET, JSON)

Both are cursor-paginated: pass ``page_size`` (max 5000) and follow
``next_cursor`` until ``has_more`` is false. A vendor-wide 24 h pull is typically
3-4 pages.

Config (voltrack/settings.py, from env):
    TWINS_API_URL    base, e.g. https://twins.transvolt.org/
    TWINS_API_TOKEN  bearer token

The exported columns are SPV-specific: ``dashboard.raw_data_columns`` maps each
SPV (or a comma-joined group like ``"MBMT,UMT"``) to the columns that exist for
that project. :func:`resolve_live_columns` picks the right list for an SPV.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

import requests
from django.conf import settings

from dashboard.raw_data_columns import (
    LIVE_24_HRS_BMS_DATA_COLUMNS,
    LIVE_24_HRS_GEOLOCATION_DATA_COLUMNS,
    resolve_spv_columns,
)
from dashboard.vendor_spv_list import VENDOR_SPV_LIST, VENDOR_SPV_LIST_SOH

logger = logging.getLogger(__name__)

# TWINS endpoints, per dataset.
DATASETS = ("points", "obd")
_ENDPOINT = {"points": "fetch_points", "obd": "fetch_obd"}
_COLUMN_MAP = {
    "points": LIVE_24_HRS_GEOLOCATION_DATA_COLUMNS,
    "obd": LIVE_24_HRS_BMS_DATA_COLUMNS,
}
_VENDOR_TABLE = {"points": VENDOR_SPV_LIST, "obd": VENDOR_SPV_LIST_SOH}

PAGE_SIZE = 5000            # TWINS hard max
# Safety stop (~2.5M rows), not a practical limit — a full fleet-wide 24h pull
# should always finish well under this. Runs off the request thread (Celery /
# background thread), so a slower, larger pull is fine; this only guards
# against a genuinely stuck/looping cursor.
MAX_PAGES = 500
_HTTP_TIMEOUT = (10, 60)   # (connect, read) — pages can be large
TWINS_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"   # e.g. 2026-09-10T00:00:00Z

# A single page request that hits a transient network blip (connection reset,
# a momentary TWINS timeout, a proxy hiccup returning HTML instead of JSON)
# used to fail the whole multi-page pull immediately, discarding every page
# already fetched. Retry the one failing page a couple of times with backoff
# before giving up -- cheap, and turns "flaky network killed the whole build"
# into "one page took an extra few seconds".
_PAGE_RETRY_ATTEMPTS = 3          # first try + 2 retries
_PAGE_RETRY_BACKOFF_SECONDS = 2   # doubles each retry: 2s, 4s


class RawLiveDataError(Exception):
    """TWINS request failed or returned an unusable payload."""


IST = ZoneInfo("Asia/Kolkata")


# ── time helpers ───────────────────────────────────────────────────────────
def to_twins_ts(value, *, assume_ist: bool = False) -> str | None:
    """
    Normalise a datetime / ISO-ish string to TWINS' ``2026-09-10T00:00:00Z``.
    Returns None for a blank value (caller then omits the param → "last 24 h").

    ``assume_ist`` -- the "24 Hrs Live Data" custom-range picker is labelled
    "(IST)" and submits a naive ``datetime-local`` value with no offset. Pass
    True for that value so it's interpreted as IST (not UTC) before being
    converted; leave False for values that are already UTC (e.g. the
    server-computed bounds in :func:`default_window`).
    """
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip().replace(" ", "T")
        if s.endswith("Z"):
            s = s[:-1]
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            # Accept a bare date (YYYY-MM-DD) → start of that day.
            dt = datetime.strptime(s[:10], "%Y-%m-%d")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    elif assume_ist:
        dt = dt.replace(tzinfo=IST).astimezone(timezone.utc).replace(tzinfo=None)
    return dt.strftime(TWINS_TS_FMT)


def default_window(tolerance_minutes: int = 0) -> tuple[str, str]:
    """
    The plain "full 24 h from now" window, as TWINS timestamps.

    ``tolerance_minutes`` widens both ends — use it when checking a client
    "last 24 h" pick against the server's own clock, so a few minutes of
    request latency / clock skew never turns a legitimate boundary pick into
    a false "outside the window" rejection.
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pad = timedelta(minutes=tolerance_minutes)
    return to_twins_ts(now - timedelta(hours=24) - pad), to_twins_ts(now + pad)


# Unix epoch *seconds* for "now" is a 10-digit number (~1.8e9 in 2026);
# epoch *milliseconds* is a 13-digit number (~1.8e12). Anything at or past
# this threshold is unambiguously milliseconds -- there's no real gps_time
# that could land here as plain seconds for centuries either direction.
_EPOCH_MS_THRESHOLD = 10**12


def gps_time_to_ist(value) -> str:
    """
    Convert a TWINS ``gps_time`` value to a readable IST string, so the
    Excel sheet doesn't make the reader do the +5:30 conversion by hand.

    ``gps_time`` comes back as a Unix epoch timestamp (e.g. ``1790667113``),
    either as seconds or milliseconds -- TWINS isn't consistent about which,
    so both are handled, along with either an int/float or that same value
    as a string. Also accepts an ISO-ish string (``2026-09-29 06:01:00`` /
    ``2026-09-29T06:01:00Z``) in case a caller ever passes one.

    Returns "" for a missing/unparseable value -- this only feeds a
    spreadsheet cell, never raises.
    """
    if value in (None, ""):
        return ""

    if isinstance(value, (int, float)):
        epoch = value
    else:
        s = str(value).strip()
        try:
            epoch = float(s)
        except ValueError:
            epoch = None

    if epoch is not None:
        if abs(epoch) >= _EPOCH_MS_THRESHOLD:
            epoch = epoch / 1000
        dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
    else:
        s = str(value).strip().replace(" ", "T")
        if s.endswith("Z"):
            s = s[:-1]
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

    dt_ist = dt.astimezone(IST)
    return dt_ist.strftime("%Y-%m-%d %H:%M:%S")


# ── column resolution (SPV-specific) ──────────────────────────────────────
def resolve_live_columns(dataset: str, spv: str) -> list[str]:
    """
    Columns to export for (dataset, spv). Keys in the column map may bundle
    several SPVs (``"MBMT,UMT"``); we split on comma and match the SPV.
    Raises :class:`RawLiveDataError` if the SPV has no mapping.
    """
    mapping = _COLUMN_MAP.get(dataset)
    if mapping is None:
        raise RawLiveDataError(f"unknown dataset {dataset!r}")
    cols = resolve_spv_columns(mapping, spv)
    if cols is None:
        raise RawLiveDataError(f"no live {dataset} columns configured for SPV {spv!r}")
    return list(dict.fromkeys(cols))


def available_live_spvs(dataset: str) -> list[str]:
    """Every SPV that has a live-column mapping for this dataset (flattened)."""
    out: list[str] = []
    for key in _COLUMN_MAP.get(dataset, {}):
        out.extend(k.strip().upper() for k in key.split(","))
    return sorted(set(out))


def vendor_for(dataset: str, spv: str) -> str | None:
    table = _VENDOR_TABLE.get(dataset, VENDOR_SPV_LIST)
    vendors = table.get((spv or "").upper()) or VENDOR_SPV_LIST.get((spv or "").upper())
    return vendors[0].strip().lower() if vendors else None


# ── TWINS fetch ──────────────────────────────────────────────────────────
def _twins_base() -> str:
    base = getattr(settings, "TWINS_API_URL", None)
    if not base:
        raise RawLiveDataError("TWINS_API_URL is not configured")
    return base.rstrip("/") + "/"


def _twins_headers() -> dict:
    token = getattr(settings, "TWINS_API_TOKEN", "") or ""
    return {"Authorization": f"Bearer {token}"} if token else {}


def _get_page_with_retries(
    url: str, params: dict, headers: dict, dataset: str, *, sleep=time.sleep, get=None,
) -> dict:
    """One TWINS page fetch, retried a couple of times on a transient
    network/response failure before raising RawLiveDataError for good."""
    last_exc: Exception | None = None
    for attempt in range(1, _PAGE_RETRY_ATTEMPTS + 1):
        try:
            resp = (get or requests.get)(url, params=params, headers=headers, timeout=_HTTP_TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as exc:
            last_exc = exc
        except ValueError as exc:  # non-JSON body
            last_exc = exc

        if attempt < _PAGE_RETRY_ATTEMPTS:
            wait = _PAGE_RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
            logger.warning(
                "raw-live %s: page request failed (attempt %d/%d), retrying in %ss: %s",
                dataset, attempt, _PAGE_RETRY_ATTEMPTS, wait, last_exc,
            )
            sleep(wait)

    raise RawLiveDataError(f"TWINS {dataset} request failed: {last_exc}") from last_exc


def fetch_live_points(
    dataset: str,
    *,
    vendor: str,
    spv: str | None = None,
    registration_number: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    page_size: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
    sleep=time.sleep,
) -> tuple[list[dict], dict]:
    """
    Fetch every page from ``/fetch_points`` or ``/fetch_obd`` (following the
    cursor) and return ``(rows, meta)``.

    ``rows`` is a flat list of point dicts across all vehicles.
    ``meta`` carries ``pages``, ``total_rows``, ``total_vehicles``, ``vendor``,
    ``spv``, ``truncated`` (True if ``max_pages`` was hit with more to go).

    ``start_time`` / ``end_time`` must already be TWINS timestamps
    (``2026-09-10T00:00:00Z``); pass None for the API's default last-24 h.
    """
    if dataset not in DATASETS:
        raise RawLiveDataError(f"dataset must be one of {DATASETS} (got {dataset!r})")
    if not vendor:
        raise RawLiveDataError("vendor is required")

    url = _twins_base() + _ENDPOINT[dataset]
    headers = _twins_headers()
    base_params: dict[str, object] = {"vendor": vendor, "page_size": min(page_size, PAGE_SIZE)}
    if spv:
        base_params["spv"] = spv
    if registration_number:
        base_params["registration_number"] = registration_number.strip()
    if start_time:
        base_params["start_time"] = start_time
    if end_time:
        base_params["end_time"] = end_time

    rows: list[dict] = []
    cursor: str | None = None
    pages = 0
    total_vehicles = 0
    truncated = False
    started = time.perf_counter()

    # One session for every page of this pull: the connection (and its TLS handshake) is reused
    # instead of being set up again for each of the pages.
    session = requests.Session()
    while True:
        params = dict(base_params)
        if cursor:
            params["cursor"] = cursor
        payload = _get_page_with_retries(url, params, headers, dataset, sleep=sleep, get=session.get)

        vehicles = payload.get("vehicles") or {}
        for reg, points in vehicles.items():
            if isinstance(points, list):
                for p in points:
                    if isinstance(p, dict):
                        p.setdefault("registration_number", reg)
                        rows.append(p)
            elif isinstance(points, dict):
                points.setdefault("registration_number", reg)
                rows.append(points)
        total_vehicles = max(total_vehicles, int(payload.get("total_vehicles") or 0))
        pages += 1

        cursor = payload.get("next_cursor")
        has_more = bool(payload.get("has_more")) and bool(cursor)
        if not has_more:
            break
        if pages >= max_pages:
            truncated = True
            logger.warning(
                "raw-live %s: hit max_pages=%d for vendor=%s spv=%s, stopping with %d rows",
                dataset, max_pages, vendor, spv, len(rows),
            )
            break

    session.close()

    meta = {
        "fetch_seconds": round(time.perf_counter() - started, 1),
        "dataset": dataset,
        "vendor": vendor,
        "spv": spv,
        "pages": pages,
        "total_rows": len(rows),
        "total_vehicles": total_vehicles,
        "truncated": truncated,
        "start_time": start_time,
        "end_time": end_time,
    }
    logger.info("raw-live %s fetched: %s", dataset, meta)
    return rows, meta


# ── Excel build ──────────────────────────────────────────────────────────
def _cell(value):
    """Flatten a value for a spreadsheet cell."""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return value


def with_gps_time_ist(rows: list[dict], columns: list[str]) -> list[str]:
    """
    Mutate ``rows`` in place, adding a ``gps_time_ist`` key next to
    ``gps_time`` on each one, and return a new column list with
    ``gps_time_ist`` inserted right after ``gps_time`` (a no-op, returning
    ``columns`` unchanged, if ``gps_time`` wasn't requested).
    """
    if "gps_time" not in columns:
        return columns
    for row in rows:
        row["gps_time_ist"] = gps_time_to_ist(row.get("gps_time"))
    out: list[str] = []
    for col in columns:
        out.append(col)
        if col == "gps_time":
            out.append("gps_time_ist")
    return out


def build_live_workbook(rows: list[dict], columns: list[str], *, sheet_name: str = "Live 24h") -> bytes:
    """
    Build an .xlsx (bytes) with ``columns`` as the header row and one row per
    point, reading only the selected columns from each dict.
    """
    return build_multi_sheet_workbook([(sheet_name, rows, columns)])


_HEADER_BG = "#1F2937"
_HEADER_FG = "#FFFFFF"


def build_multi_sheet_workbook(sheets: list[tuple[str, list[dict], list[str]]]) -> bytes:
    """
    One .xlsx with a sheet per ``(name, rows, columns)`` entry — used when the
    user asks for both the geolocation and BMS datasets in a single download.

    The header row is styled (dark fill, bold white text) to stand out from
    the data, and an Excel autofilter is turned on over the whole sheet by
    default so a reader can filter/sort immediately without having to select
    the range and enable it themselves.

    Written with XlsxWriter in constant-memory mode: a 24 h fleet pull is
    hundreds of thousands of rows, and this is several times faster than
    openpyxl's write-only mode while using no more memory. Text is always
    stored as text (a value like ``=A1`` or ``0123`` is never turned into a
    formula or a number), and NaN / infinity become Excel errors instead of
    failing the build.
    """
    import xlsxwriter

    buf = BytesIO()
    wb = xlsxwriter.Workbook(buf, {
        "constant_memory": True,
        "strings_to_numbers": False,
        "strings_to_formulas": False,
        "strings_to_urls": False,
        "nan_inf_to_errors": True,
    })
    header_fmt = wb.add_format({"bold": True, "font_color": _HEADER_FG, "bg_color": _HEADER_BG})
    flat = (dict, list, tuple)
    for name, rows, columns in sheets:
        ws = wb.add_worksheet((name or "Sheet")[:31])
        ws.write_row(0, 0, columns, header_fmt)
        for r, row in enumerate(rows, start=1):
            get = row.get
            values = [get(col) for col in columns]
            for k, v in enumerate(values):      # nested values are stored as JSON text
                if type(v) in flat:
                    values[k] = _cell(v)
            ws.write_row(r, 0, values)
        ws.autofilter(0, 0, len(rows), max(len(columns), 1) - 1)
    wb.close()
    return buf.getvalue()


def fetch_live_workbook(
    dataset: str,
    *,
    spv: str,
    columns: list[str] | None = None,
    registration_number: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    vendor: str | None = None,
) -> tuple[bytes, dict]:
    """
    End-to-end: resolve vendor + columns for the SPV, page all data from TWINS,
    and return ``(xlsx_bytes, meta)``. ``columns`` defaults to the full
    SPV-specific list; pass a subset to export only those.
    """
    vendor = vendor or vendor_for(dataset, spv)
    if not vendor:
        raise RawLiveDataError(f"no vendor configured for SPV {spv!r}")

    allowed = resolve_live_columns(dataset, spv)
    if columns:
        chosen = [c for c in columns if c in allowed]
        if not chosen:
            raise RawLiveDataError("none of the requested columns are valid for this SPV")
    else:
        chosen = allowed

    rows, meta = fetch_live_points(
        dataset,
        vendor=vendor,
        spv=spv,
        registration_number=registration_number,
        start_time=start_time,
        end_time=end_time,
    )
    meta["columns"] = chosen
    return build_live_workbook(rows, chosen), meta
