import json
import hashlib
import logging
import requests
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.cache import cache
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from django.http import JsonResponse
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

# ── TWINS SPV overrides (project code → value TWINS API expects) ───────────────
# TWINS uses lowercase spv values; some projects need a different slug entirely.
_TWINS_SPV_OVERRIDES = {
    "NAGPUR": getattr(settings, "TWINS_NAGPUR_SPV", "nagpur"),
}

def _twins_spv(selected_project: str) -> str:
    """Return the SPV string the TWINS API expects for a given project code."""
    return _TWINS_SPV_OVERRIDES.get(selected_project, selected_project.lower())

IST = ZoneInfo("Asia/Kolkata")

# ── API routing ────────────────────────────────────────────────────────────────
#  BMS Raw Parsed  →  intangles/ULTRATECH  +  eka/NAGPUR
#  BMS             →  intangles/MBMT, intangles/UMT, intangles/VECV
# ──────────────────────────────────────────────────────────────────────────────

BMS_RAW_PARSED_SPV = {"ULTRATECH", "NAGPUR"}   # uppercase SPV names
BMS_SPV            = {"MBMT", "UMT", "VECV"}   # uppercase SPV names - VECV uses /bms endpoint


def _which_api(spv: str) -> str:
    """Return 'bms_raw_parsed' or 'bms' based on SPV."""
    spv_up = spv.upper()
    if spv_up in BMS_RAW_PARSED_SPV:
        return "bms_raw_parsed"
    return "bms"


# ── Column sets per API + vendor ───────────────────────────────────────────────

_COMMON_TIME_COLS = [
    "registration_number", "vendor", "spv",
    "gps_time", "event_datetime",
]

# /raw-parsed/bms-raw-parsed  — intangles/ULTRATECH
_BMS_RAW_INTANGLES_COLS = _COMMON_TIME_COLS + [
    "soc", "soh",
    "temperature_highest", "temperature_lowest",
    "cell_temperature_highest", "cell_temperature_lowest",
    "voltage", "current",
    # Pack-level temps — fetch all so max_val can pick the true hottest
    "a_cell_temperature_highest", "b_cell_temperature_highest", "c_cell_temperature_highest",
    "a_cell_temperature_lowest",  "b_cell_temperature_lowest",  "c_cell_temperature_lowest",
]

# /raw-parsed/bms-raw-parsed  — eka/NAGPUR
_BMS_RAW_EKA_COLS = _COMMON_TIME_COLS + [
    "c_battery_pack_soc",     "b_battery_pack_soc",     "a_battery_pack_soc",
    "c_cell_temperature_highest", "b_cell_temperature_highest", "a_cell_temperature_highest",
    "c_cell_temperature_lowest",  "b_cell_temperature_lowest",  "a_cell_temperature_lowest",
    "c_battery_pack_voltage", "b_battery_pack_voltage", "a_battery_pack_voltage",
    "c_battery_pack_current", "b_battery_pack_current", "a_battery_pack_current",
    "soh_c_battery",          "soh_b_battery",          "soh_a_battery",
]

_BMS_INTANGLES_COLS = _COMMON_TIME_COLS + [
    "soc",
    "cell_temperature_highest", "cell_temperature_lowest",
    "a_battery_pack_soc",     "b_battery_pack_soc",
    "a_cell_temperature_highest", "a_cell_temperature_lowest",
    "b_cell_temperature_highest", "b_cell_temperature_lowest",
    "c_cell_temperature_highest", "c_cell_temperature_lowest", 
    "a_battery_pack_voltage", "b_battery_pack_voltage",
    "a_battery_pack_current", "b_battery_pack_current",
    "hves1_voltage_level",    "hves1_current",
    "hves1_highest_cell_temperature",
    "soh",
]


def _columns_for(api_key: str, vendor: str) -> list[str]:
    if api_key == "bms_raw_parsed":
        return _BMS_RAW_EKA_COLS if vendor == "eka" else _BMS_RAW_INTANGLES_COLS
    return _BMS_INTANGLES_COLS


# ── Field mappings — temp uses max/min across ALL pack fields ──────────────────

VENDOR_FIELD_MAP = {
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
            "cell_temperature_highest",     # gti / jm_baxi / eim
            "hves1_highest_cell_temperature",
            "a_cell_temperature_highest",
            "b_cell_temperature_highest",
            "c_cell_temperature_highest",   
        ],
        "temp_lowest": [
            "temperature_lowest",
            "cell_temperature_lowest",      # gti / jm_baxi / eim
            "a_cell_temperature_lowest",
            "b_cell_temperature_lowest",
            "c_cell_temperature_lowest",   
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


# ── Timestamp helpers ──────────────────────────────────────────────────────────

def _parse_event_datetime(val):
    if not val:
        return None
    s = str(val).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def _parse_gps_time(val):
    if val is None:
        return None
    try:
        ts = int(val)
        # Handle millisecond timestamps (13-digit)
        if ts > 1e12:
            ts = ts // 1000
        return datetime.fromtimestamp(ts, tz=IST)
    except (ValueError, TypeError, OSError):
        return None


def get_ist_dt(record):
    """
    Prefer event_datetime if it contains a time component (not date-only).
    Date-only strings like '2026-03-18' parse to midnight — fall back to gps_time.
    """
    raw = record.get("event_datetime")
    if raw:
        s = str(raw).strip()
        has_time = (' ' in s or 'T' in s)
        if has_time:
            dt = _parse_event_datetime(s)
            if dt:
                return dt
    return _parse_gps_time(record.get("gps_time"))


def ist_display(record):
    dt = get_ist_dt(record)
    return dt.strftime("%d %b %Y, %I:%M %p") if dt else "-"


def ist_chart_label(record):
    dt = get_ist_dt(record)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt else None


def _format_duration(seconds):
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}"


# ── Field extraction ───────────────────────────────────────────────────────────

def first_val(record, keys):
    """Return the first non-None numeric value across keys."""
    for k in keys:
        v = record.get(k)
        if v is not None:
            try:
                return float(v)
            except (ValueError, TypeError):
                return v
    return None


def max_val(record, keys):
    """Return the MAXIMUM numeric value across all keys (used for temp_highest)."""
    values = []
    for k in keys:
        v = record.get(k)
        if v is not None:
            try:
                values.append(float(v))
            except (ValueError, TypeError):
                pass
    return max(values) if values else None


def min_val(record, keys):
    """Return the MINIMUM numeric value across all keys (used for temp_lowest)."""
    values = []
    for k in keys:
        v = record.get(k)
        if v is not None:
            try:
                values.append(float(v))
            except (ValueError, TypeError):
                pass
    return min(values) if values else None


def extract_fields(record, vendor):
    fmap = VENDOR_FIELD_MAP.get(vendor, {})
    if not fmap:
        fmap = VENDOR_FIELD_MAP.get("intangles", {})

    return {
        # Use max across all packs — ensures the hottest cell is always captured
        "temp_highest": max_val(record, fmap.get("temp_highest", [])),
        # Use min across all packs — ensures the coldest cell is always captured
        "temp_lowest":  min_val(record, fmap.get("temp_lowest",  [])),
        "soc":          first_val(record, fmap.get("soc",        [])),
        "voltage":      first_val(record, fmap.get("voltage",    [])),
        "current":      first_val(record, fmap.get("current",    [])),
        "soh":          first_val(record, fmap.get("soh",        [])),
    }


def is_complete(fields):
    """A record is 'complete' if it has temperature (at least one field)."""
    return fields["temp_highest"] is not None or fields["temp_lowest"] is not None


# ── Pack-level field mapping ────────────────────────────────────────────────────
# Per-pack temp & SOC field names, keyed by vendor.
# Values are plain column names in the raw API response.

PACK_FIELD_MAP = {
    "eka": {
        "packs": ["A", "B", "C"],
        "temp": {
            "A": "a_cell_temperature_highest",
            "B": "b_cell_temperature_highest",
            "C": "c_cell_temperature_highest",
        },
        "soc": {
            "A": "a_battery_pack_soc",
            "B": "b_battery_pack_soc",
            "C": "c_battery_pack_soc",
        },
        "voltage": {
            "A": "a_battery_pack_voltage",
            "B": "b_battery_pack_voltage",
            "C": "c_battery_pack_voltage",
        },
        "current": {
            "A": "a_battery_pack_current",
            "B": "b_battery_pack_current",
            "C": "c_battery_pack_current",
        },
    },
    "intangles": {
        "packs": ["A", "B", "C"],
        "temp": {
            "A": "a_cell_temperature_highest",
            "B": "b_cell_temperature_highest",
            "C": "c_cell_temperature_highest",
        },
        "soc": {
            "A": "a_battery_pack_soc",
            "B": "b_battery_pack_soc",
            # Pack C SOC not available for intangles
        },
        "voltage": {
            "A": "a_battery_pack_voltage",
            "B": "b_battery_pack_voltage",
        },
        "current": {
            "A": "a_battery_pack_current",
            "B": "b_battery_pack_current",
        },
    },
}


def _safe_float(val):
    """Convert a value to float, returning None on failure."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def temp_color_class(t):
    if t is None:   return "gray"
    if t >= 40:     return "red"
    if t >= 35:     return "orange"
    if t >= 30:     return "yellow"
    return "green"


def temp_label_str(t):
    if t is None:   return "-"
    if t >= 40:     return "Critical"
    if t >= 35:     return "Hot"
    if t >= 30:     return "Warm"
    return "Normal"


# ── API calls ──────────────────────────────────────────────────────────────────

def _headers():
    return {
        "X-API-KEY": settings.VOLTRACK_API_TOKEN
    }


def _fetch(url, timeout=30):
    r = requests.get(url, headers=_headers(), timeout=timeout)
    r.raise_for_status()
    return r.json()


def fetch_bms_raw_parsed(vendor, spv, reg, date, columns=None, cursor=None):
    params = (
        f"registration_number={reg}"
        f"&vendor={vendor}"
        f"&spv={spv}"
        f"&start_date={date}"
        f"&end_date={date}"
    )
    if columns:
        params += f"&columns={','.join(columns)}"
    if cursor:
        params += f"&cursor={cursor}"
    base = settings.VOLTRACK_API_BASE_URL.rstrip("/")
    url = f"{base}/raw-parsed/bms-raw-parsed?{params}"
    return _fetch(url)


def fetch_bms(vendor, spv, reg, date, columns=None, cursor=None):
    start_date = (datetime.strptime(date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    params = (
        f"registration_number={reg}"
        f"&vendor={vendor}"
        f"&spv={spv}"
        f"&start_date={start_date}"
        f"&end_date={date}"
    )
    if columns:
        params += f"&columns={','.join(columns)}"
    if cursor:
        params += f"&cursor={cursor}"
    base = settings.VOLTRACK_API_BASE_URL.rstrip("/")
    url = f"{base}/bms/updated?{params}"
    return _fetch(url)


def fetch_mcu_raw_parsed(vendor, spv, reg, date, columns=None, cursor=None):
    start_date = (datetime.strptime(date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    params = (
        f"registration_number={reg}"
        f"&vendor={vendor}"
        f"&spv={spv}"
        f"&start_date={start_date}"
        f"&end_date={date}"
    )
    # NOTE: the mcu-raw-parsed endpoint no longer accepts a `columns` param and
    # returns HTTP 400 ("Unknown parameters: columns") if sent. The full record
    # already includes the motor fields we need, so `columns` is accepted for
    # backward compatibility but intentionally not forwarded.
    if cursor:
        params += f"&cursor={cursor}"
    base = settings.VOLTRACK_API_BASE_URL.rstrip("/")
    url = f"{base}/raw-parsed/mcu-raw-parsed?{params}"
    return _fetch(url)


def fetch_twins_temp_soc(vendor, spv, reg, date, page_size=5000, cursor=None, timeout=30):
    """Fetch live/near-live temp-vs-SOC data from the TWINS /fetch_temp_soc endpoint.

    The records returned already use the same field names as the VOLTRACK
    bms-raw-parsed API (soc/temperature_highest/voltage/current for intangles,
    a_/b_/c_ pack fields + soh_*_battery for eka), so they feed straight into
    _records_to_chart_series without extra normalization.

    Returns a dict like: {"data": [...records...], "pagination": {"has_more": bool, "next_cursor": str}}
    """
    base = getattr(settings, "TWINS_API_URL", None)
    token = getattr(settings, "TWINS_API_TOKEN", None)
    if not base:
        raise requests.exceptions.RequestException("TWINS_API_URL not configured")

    base = base.rstrip("/")
    params = (
        f"vendor={vendor}"
        f"&spv={spv}"
        f"&page_size={page_size}"
        f"&registration_number={reg}"
    )
    if cursor:
        # TWINS expects only `cursor` on continuation requests (matches
        # fetch_geo_adapter.py's proven-working pagination against the same
        # TWINS API family). Sending an extra `next_cursor` param alongside it
        # was a guess that could make TWINS mishandle/stop pagination early,
        # truncating the "last 24h" series well before 24h of data was fetched.
        params += f"&cursor={cursor}"

    url = f"{base}/fetch_temp_soc?{params}"

    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    r = requests.get(url, headers=headers or None, timeout=timeout)
    r.raise_for_status()
    j = r.json()

    # TWINS returns a `vehicles` mapping and top-level pagination fields
    vehicles = j.get("vehicles", {}) or {}
    records = vehicles.get(reg, []) or vehicles.get(reg.upper(), []) or vehicles.get(reg.lower(), []) or []

    has_more = bool(j.get("has_more"))
    next_cursor = j.get("next_cursor")

    return {"data": records, "pagination": {"has_more": has_more, "next_cursor": next_cursor}}


# ── Empty context helper ───────────────────────────────────────────────────────

def _empty_ctx(vendor, reg, spv, date):
    return {
        "vendor":                  vendor,
        "registration_number":     reg,
        "spv":                     spv,
        "selected_date":           date,
        "vehicle":                 None,
        "stats":                   None,
        "error":                   None,
        "validation_error":        None,
        "chart_timestamps":        json.dumps([]),
        "chart_soc":               json.dumps([]),
        "chart_temp_high":         json.dumps([]),
        "chart_temp_low":          json.dumps([]),
        "chart_voltage":           json.dumps([]),
        "chart_current":           json.dumps([]),
        # Pack-level arrays
        "pack_temp_a":             json.dumps([]),
        "pack_temp_b":             json.dumps([]),
        "pack_temp_c":             json.dumps([]),
        "pack_soc_a":              json.dumps([]),
        "pack_soc_b":              json.dumps([]),
        "pack_soc_c":              json.dumps([]),
        "pack_volt_a":             json.dumps([]),
        "pack_volt_b":             json.dumps([]),
        "pack_volt_c":             json.dumps([]),
        "pack_curr_a":             json.dumps([]),
        "pack_curr_b":             json.dumps([]),
        "pack_curr_c":             json.dumps([]),
        "has_pack_data":           json.dumps(False),
        "overheat_intervals":      [],
        "total_overheat_duration": "--",
        "api_used":                "",
        # Pagination
        "has_more":                json.dumps(False),
        "next_cursor":             json.dumps(None),
    }


# ── Records → chart series helper (reused by both views) ──────────────────────

def _records_to_chart_series(records, vendor):
    """
    Given a sorted list of records, return a dict with chart arrays.
    Also returns first_fields/first_record for summary stats,
    and per-pack arrays for pack-wise charts.
    """
    chart_timestamps = []
    chart_soc        = []
    chart_temp_high  = []
    chart_temp_low   = []
    chart_voltage    = []
    chart_current    = []

    # Pack-level arrays
    pack_temp_a = []
    pack_temp_b = []
    pack_temp_c = []
    pack_soc_a  = []
    pack_soc_b  = []
    pack_soc_c  = []
    pack_volt_a = []
    pack_volt_b = []
    pack_volt_c = []
    pack_curr_a = []
    pack_curr_b = []
    pack_curr_c = []

    pfmap = PACK_FIELD_MAP.get(vendor, PACK_FIELD_MAP.get("intangles", {}))
    temp_cols = pfmap.get("temp", {})
    soc_cols  = pfmap.get("soc", {})
    volt_cols = pfmap.get("voltage", {})
    curr_cols = pfmap.get("current", {})

    first_fields = None
    first_record = None

    for rec in records:
        fields = extract_fields(rec, vendor)

        if first_fields is None and is_complete(fields):
            first_fields = fields
            first_record = rec

        label = ist_chart_label(rec)
        if label is None:
            continue

        chart_timestamps.append(label)
        chart_soc.append(fields["soc"])
        chart_temp_high.append(fields["temp_highest"])
        chart_temp_low.append(fields["temp_lowest"])
        chart_voltage.append(fields["voltage"])
        chart_current.append(fields["current"])

        # Extract pack-level values
        pack_temp_a.append(_safe_float(rec.get(temp_cols.get("A"))))
        pack_temp_b.append(_safe_float(rec.get(temp_cols.get("B"))))
        pack_temp_c.append(_safe_float(rec.get(temp_cols.get("C"))))
        pack_soc_a.append(_safe_float(rec.get(soc_cols.get("A"))))
        pack_soc_b.append(_safe_float(rec.get(soc_cols.get("B"))))
        pack_soc_c.append(_safe_float(rec.get(soc_cols.get("C"))))
        pack_volt_a.append(_safe_float(rec.get(volt_cols.get("A"))))
        pack_volt_b.append(_safe_float(rec.get(volt_cols.get("B"))))
        pack_volt_c.append(_safe_float(rec.get(volt_cols.get("C"))))
        pack_curr_a.append(_safe_float(rec.get(curr_cols.get("A"))))
        pack_curr_b.append(_safe_float(rec.get(curr_cols.get("B"))))
        pack_curr_c.append(_safe_float(rec.get(curr_cols.get("C"))))

    # Determine whether any pack data actually exists
    has_pack_data = (
        any(v is not None for v in pack_temp_a) or
        any(v is not None for v in pack_temp_b) or
        any(v is not None for v in pack_temp_c) or
        any(v is not None for v in pack_volt_a) or
        any(v is not None for v in pack_volt_b) or
        any(v is not None for v in pack_volt_c)
    )

    return {
        "chart_timestamps": chart_timestamps,
        "chart_soc":        chart_soc,
        "chart_temp_high":  chart_temp_high,
        "chart_temp_low":   chart_temp_low,
        "chart_voltage":    chart_voltage,
        "chart_current":    chart_current,
        "pack_temp_a":      pack_temp_a,
        "pack_temp_b":      pack_temp_b,
        "pack_temp_c":      pack_temp_c,
        "pack_soc_a":       pack_soc_a,
        "pack_soc_b":       pack_soc_b,
        "pack_soc_c":       pack_soc_c,
        "pack_volt_a":      pack_volt_a,
        "pack_volt_b":      pack_volt_b,
        "pack_volt_c":      pack_volt_c,
        "pack_curr_a":      pack_curr_a,
        "pack_curr_b":      pack_curr_b,
        "pack_curr_c":      pack_curr_c,
        "has_pack_data":    has_pack_data,
        "first_fields":     first_fields,
        "first_record":     first_record,
    }


# ── Intervention logs helper ─────────────────────────────────────────────────

def fetch_intervention_logs_for_vehicle(registration_number, start_date, end_date):
    """
    Fetch battery intervention logs for a vehicle within a date range.
    Returns a list of dicts with date, issue_id, issue, and severity for chart overlay.
    """
    try:
        logs = BatteryInterventionLog.objects.filter(
            vehicle_number=registration_number,
            issue_reported_date__gte=start_date,
            issue_reported_date__lte=end_date
        ).values(
            'issue_id',
            'issue_reported_date',
            'issue_resolved_date',
            'issue',
            'severity',
            'alarm_type',
            'status',
            'cause',
            'solution',
            'observation',
            'preventive_measures',
            'depot',
            'project_depot',
            'vehicle_model',
            'resolved_by',
            'downtime_hours',
            'remarks',
        ).order_by('issue_reported_date')
        
        intervention_data = []
        for log in logs:
            intervention_data.append({
                'date': log['issue_reported_date'].isoformat(),
                'resolved_date': log['issue_resolved_date'].isoformat() if log.get('issue_resolved_date') else None,
                'issue_id': log['issue_id'],
                'issue': log['issue'] or 'No description',
                'severity': log['severity'],
                'alarm_type': log['alarm_type'],
                'status': log.get('status'),
                'cause': log.get('cause') or '',
                'solution': log.get('solution') or '',
                'observation': log.get('observation') or '',
                'preventive_measures': log.get('preventive_measures') or '',
                'depot': log.get('depot') or '',
                'project_depot': log.get('project_depot') or '',
                'vehicle_model': log.get('vehicle_model') or '',
                'resolved_by': log.get('resolved_by') or '',
                'downtime_hours': log.get('downtime_hours'),
                'remarks': log.get('remarks') or '',
            })
        return intervention_data
    except Exception as e:
        logger.warning(f"Failed to fetch intervention logs: {str(e)}")
        return []

# ── View ───────────────────────────────────────────────────────────────────────

@login_required
def battery_temp_vs_soc(request):
    selected_project = request.session.get("selected_project", "ULTRATECH")

    spv_override = request.GET.get("spv", "").strip().upper()
    if spv_override:
        selected_project = spv_override

    is_embed = request.GET.get("embed", "").lower() in ("1", "true", "yes")

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg  = request.GET.get("registration_number", "").strip().upper()
    spv  = selected_project
    date = request.GET.get("date", "").strip()
    
    # Default to today's date (IST) if not provided
    if not date:
        date = datetime.now(IST).strftime("%Y-%m-%d")

    logger.info(f"battery_temp_vs_soc called: reg={reg}, date={date}, spv={spv}, vendor={vendor}, spv_override={spv_override}")
    print(f"DEBUG battery_temp_vs_soc: reg={reg}, date={date}, spv={spv}, vendor={vendor}")

    ctx = _empty_ctx(vendor, reg, spv, date)
    ctx["is_embed"] = is_embed

    if not reg:
        logger.warning(f"Missing registration_number: reg={reg}")
        return render(request, "battery/battery_temp_vs_soc.html", ctx)

    if not vendor:
        ctx["error"] = "No vendor configured for the current project. Please switch projects."
        return render(request, "battery/battery_temp_vs_soc.html", ctx)

    # Fast path — render the page shell immediately.
    # All chart data is fetched client-side via the JSON API endpoint.
    ctx["lazy_load"] = True
    # The modal uses the full chart page in embed mode. It contains the same
    # lazy data loading, anomaly summary, and pack analysis as the main view.
    return render(request, "battery/battery_temp_vs_soc.html", ctx)


@login_required
def battery_temp_vs_soc_api(request):
    """
    JSON API endpoint for battery data - used by AJAX requests from modals
    AND by the lazy-pagination JS to fetch subsequent pages.

    Accepts an optional `cursor` GET param to fetch the next page.
    Returns chart-ready series arrays + pagination info.
    """
    # Start from the session project set by the context processor / middleware,
    # then allow an explicit ?spv= override from the caller.
    selected_project = request.session.get("selected_project", "ULTRATECH")

    spv_override = request.GET.get("spv", "").strip().upper()
    if spv_override:
        selected_project = spv_override

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg    = request.GET.get("registration_number", "").strip().upper()
    spv    = selected_project
    date   = request.GET.get("date", "").strip()
    cursor = request.GET.get("cursor", "").strip() or None
    pack_chart = request.GET.get("pack_chart", "").strip().lower()
    pack_chart_mode = pack_chart if pack_chart in {"soc", "voltage"} else None

    # Default to today's date (IST) if not provided
    if not date:
        date = datetime.now(IST).strftime("%Y-%m-%d")

    if not reg:
        return JsonResponse({"error": "Missing registration_number"}, status=400)

    if not vendor:
        return JsonResponse({"error": "No vendor configured for this project"}, status=400)

    cache_key = None
    cache_timeout = None
    if pack_chart_mode:
        cache_identity = "|".join((spv, vendor, reg, date, pack_chart_mode, cursor or ""))
        cache_digest = hashlib.sha256(cache_identity.encode("utf-8")).hexdigest()
        cache_key = f"battery-temp-vs-soc:pack-chart:v1:{cache_digest}"
        cache_timeout = (
            60 if date == datetime.now(IST).strftime("%Y-%m-%d")
            else 6 * 60 * 60
        )
        cached_response = cache.get(cache_key)
        if cached_response is not None:
            return JsonResponse(cached_response)

    # SPV value that TWINS expects (lowercase / overridden)
    twins_spv = _twins_spv(selected_project)

    try:
        # Default first fetch for today's/live data comes from TWINS (fast).
        # Keep existing VOLTRACK APIs as fallback and for historical dates.
        today_str = datetime.now(IST).strftime("%Y-%m-%d")
        use_twins = (date == today_str)

        if use_twins:
            try:
                # Pass the TWINS-specific spv (lowercase/overridden) so the API
                # receives the correct value regardless of session project casing.
                raw = fetch_twins_temp_soc(vendor, twins_spv, reg, date, page_size=5000, cursor=cursor)
                raw.setdefault("api_used", "twins")
            except requests.exceptions.RequestException:
                # Fallback to regular VOLTRACK APIs if TWINS fails
                api_key = _which_api(spv)
                cols = _columns_for(api_key, vendor)
                if api_key == "bms_raw_parsed":
                    raw = fetch_bms_raw_parsed(vendor, spv, reg, date, columns=cols, cursor=cursor)
                else:
                    raw = fetch_bms(vendor, spv, reg, date, columns=cols, cursor=cursor)
        else:
            api_key = _which_api(spv)
            cols = _columns_for(api_key, vendor)
            if api_key == "bms_raw_parsed":
                raw = fetch_bms_raw_parsed(vendor, spv, reg, date, columns=cols, cursor=cursor)
            else:
                raw = fetch_bms(vendor, spv, reg, date, columns=cols, cursor=cursor)

        # Pack imbalance charts use only BMS pack data, not MCU or intervention
        # data. Avoid repeating those unrelated upstream requests per BMS page.
        mcu_timestamps    = []
        motor_temperature = []
        motor_power       = []
        motor_torque      = []
        if not pack_chart_mode:
            try:
                mcu_raw = fetch_mcu_raw_parsed(vendor, spv, reg, date, columns=[
                    "registration_number", "gps_time", "event_datetime", "vendor", "spv",
                    "motor_temperature", "motor_power", "motor_torque",
                ], cursor=cursor)
                mcu_records = mcu_raw.get("data", [])
                mcu_records = sorted(
                    mcu_records,
                    key=lambda r: get_ist_dt(r) or datetime.min.replace(tzinfo=IST)
                )
                for rec in mcu_records:
                    label = ist_chart_label(rec)
                    if label is None:
                        continue
                    mcu_timestamps.append(label)
                    motor_temperature.append(_safe_float(rec.get("motor_temperature")))
                    motor_power.append(_safe_float(rec.get("motor_power")))
                    motor_torque.append(_safe_float(rec.get("motor_torque")))
            except requests.exceptions.RequestException:
                mcu_timestamps    = []
                motor_temperature = []
                motor_power       = []
                motor_torque      = []

        records = raw.get("data", [])
        pagination  = raw.get("pagination", {})
        has_more    = pagination.get("has_more", False)
        next_cursor = pagination.get("next_cursor", None)

        if not records:
            # A later page returning empty is fine — just signal done
            response_data = {
                "success":    True,
                "stats":      None,
                "has_more":   False,
                "next_cursor": None,
                "chart_timestamps": [],
                "chart_soc":        [],
                "chart_temp_high":  [],
                "chart_temp_low":   [],
                "chart_voltage":    [],
                "chart_current":    [],
                "pack_temp_a":      [],
                "pack_temp_b":      [],
                "pack_temp_c":      [],
                "pack_soc_a":       [],
                "pack_soc_b":       [],
                "pack_soc_c":       [],
                "pack_volt_a":      [],
                "pack_volt_b":      [],
                "pack_volt_c":      [],
                "pack_curr_a":      [],
                "pack_curr_b":      [],
                "pack_curr_c":      [],
                "has_pack_data":    False,
                "chart_motor_timestamps":   [],
                "chart_motor_temperature":  [],
                "chart_motor_power":        [],
                "chart_motor_torque":       [],
            }
            if cache_key:
                cache.set(cache_key, response_data, cache_timeout)
            return JsonResponse(response_data)

        # Sort ascending by IST timestamp
        records = sorted(
            records,
            key=lambda r: get_ist_dt(r) or datetime.min.replace(tzinfo=IST)
        )

        series = _records_to_chart_series(records, vendor)
        chart_timestamps = series["chart_timestamps"]
        chart_soc        = series["chart_soc"]
        chart_temp_high  = series["chart_temp_high"]
        chart_temp_low   = series["chart_temp_low"]
        chart_voltage    = series["chart_voltage"]
        chart_current    = series["chart_current"]

        if not chart_timestamps:
            return JsonResponse({"error": "No valid timestamps in data"}, status=404)

        valid_temps = [t for t in chart_temp_high if t is not None]
        valid_soc   = [s for s in chart_soc       if s is not None]

        stats = {
            "registration_number": reg,
            "date":         date,
            "spv":          spv,
            "vendor":       vendor,
            "max_temp":     max(valid_temps) if valid_temps else None,
            "min_temp":     min(valid_temps) if valid_temps else None,
            "avg_soc":      round(sum(valid_soc) / len(valid_soc), 1) if valid_soc else None,
            "total_points": len(chart_timestamps),
            "soh":          series["first_fields"]["soh"] if series.get("first_fields") else None,
        }

        # Fetch intervention logs for past 30 days
        selected_date = datetime.strptime(date, "%Y-%m-%d").date()
        start_date = selected_date - timedelta(days=30)
        end_date = selected_date
        intervention_logs = (
            [] if pack_chart_mode
            else fetch_intervention_logs_for_vehicle(reg, start_date, end_date)
        )

        response_data = {
            "success":            True,
            "stats":              stats,
            "has_more":           has_more,
            "next_cursor":        next_cursor,
            "chart_timestamps":   chart_timestamps,
            "chart_soc":          chart_soc,
            "chart_temp_high":    chart_temp_high,
            "chart_temp_low":     chart_temp_low,
            "chart_voltage":      chart_voltage,
            "chart_current":      chart_current,
            "chart_motor_timestamps":  mcu_timestamps,
            "chart_motor_temperature": motor_temperature,
            "chart_motor_power":       motor_power,
            "chart_motor_torque":      motor_torque,
            "pack_temp_a":        series["pack_temp_a"],
            "pack_temp_b":        series["pack_temp_b"],
            "pack_temp_c":        series["pack_temp_c"],
            "pack_soc_a":         series["pack_soc_a"],
            "pack_soc_b":         series["pack_soc_b"],
            "pack_soc_c":         series["pack_soc_c"],
            "pack_volt_a":        series["pack_volt_a"],
            "pack_volt_b":        series["pack_volt_b"],
            "pack_volt_c":        series["pack_volt_c"],
            "pack_curr_a":        series["pack_curr_a"],
            "pack_curr_b":        series["pack_curr_b"],
            "pack_curr_c":        series["pack_curr_c"],
            "has_pack_data":      series["has_pack_data"],
            "intervention_logs":  intervention_logs,
        }
        if cache_key:
            cache.set(cache_key, response_data, cache_timeout)
        return JsonResponse(response_data)

    except requests.exceptions.RequestException:
        logger.exception("temp-vs-soc API: upstream data request failed")
        return JsonResponse(
            {"error": "The data service is temporarily unavailable. Please try again in a few minutes."},
            status=502,
        )
    except Exception:
        logger.exception("temp-vs-soc API: unexpected error")
        return JsonResponse(
            {"error": "Something went wrong while loading this data. Please try again."},
            status=500,
        )
