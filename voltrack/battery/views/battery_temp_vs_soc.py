import json
import logging
import requests
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from django.http import JsonResponse

logger = logging.getLogger(__name__)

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

# /bms  — intangles/MBMT, intangles/UMT, intangles/VECV
# FIX: added c_cell_temperature_highest/lowest so all 3 packs are fetched
_BMS_INTANGLES_COLS = _COMMON_TIME_COLS + [
    "soc",
    "a_battery_pack_soc",     "b_battery_pack_soc",
    "a_cell_temperature_highest", "a_cell_temperature_lowest",
    "b_cell_temperature_highest", "b_cell_temperature_lowest",
    "c_cell_temperature_highest", "c_cell_temperature_lowest",  # <-- added pack c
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
        # FIX: include ALL pack fields so max_val always finds the true hottest cell
        "temp_highest": [
            "temperature_highest",
            "hves1_highest_cell_temperature",
            "a_cell_temperature_highest",
            "b_cell_temperature_highest",
            "c_cell_temperature_highest",   # <-- was missing
        ],
        "temp_lowest": [
            "temperature_lowest",
            "a_cell_temperature_lowest",
            "b_cell_temperature_lowest",
            "c_cell_temperature_lowest",    # <-- was missing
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


def fetch_bms_raw_parsed(vendor, spv, reg, date, columns=None):
    params = (
        f"registration_number={reg}"
        f"&vendor={vendor}"
        f"&spv={spv}"
        f"&start_date={date}"
        f"&end_date={date}"
    )
    if columns:
        params += f"&columns={','.join(columns)}"
    base = settings.VOLTRACK_API_BASE_URL.rstrip("/")
    url = f"{base}/raw-parsed/bms-raw-parsed?{params}"
    return _fetch(url)


def fetch_bms(vendor, spv, reg, date, columns=None):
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
    base = settings.VOLTRACK_API_BASE_URL.rstrip("/")
    url = f"{base}/bms?{params}"
    return _fetch(url)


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
        "overheat_intervals":      [],
        "total_overheat_duration": "--",
        "api_used":                "",
    }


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

    logger.info(f"battery_temp_vs_soc called: reg={reg}, date={date}, spv={spv}, vendor={vendor}, spv_override={spv_override}")
    print(f"DEBUG battery_temp_vs_soc: reg={reg}, date={date}, spv={spv}, vendor={vendor}")

    ctx = _empty_ctx(vendor, reg, spv, date)
    ctx["is_embed"] = is_embed

    if not reg or not date:
        logger.warning(f"Missing reg or date: reg={reg}, date={date}")
        return render(request, "battery/battery_temp_vs_soc.html", ctx)

    if not vendor:
        ctx["error"] = "No vendor configured for the current project. Please switch projects."
        return render(request, "battery/battery_temp_vs_soc.html", ctx)

    try:
        # ── 1. Decide which API to call ────────────────────────────
        api_key = _which_api(spv)
        cols    = _columns_for(api_key, vendor)
        ctx["api_used"] = api_key

        print(f"DEBUG: API key={api_key}, vendor={vendor}, columns={cols[:5]}...")

        # ── 2. Fetch data ──────────────────────────────────────────
        if api_key == "bms_raw_parsed":
            print(f"DEBUG: Calling fetch_bms_raw_parsed({vendor}, {spv}, {reg}, {date})")
            raw = fetch_bms_raw_parsed(vendor, spv, reg, date, columns=cols)
        else:
            print(f"DEBUG: Calling fetch_bms({vendor}, {spv}, {reg}, {date})")
            raw = fetch_bms(vendor, spv, reg, date, columns=cols)

        records = raw.get("data", [])
        print(f"DEBUG: Got {len(records)} records from API")

        if not records:
            ctx["error"] = (
                f"No battery data found for vehicle {reg} on {date}. "
                "Please verify the vehicle number and date."
            )
            print(f"DEBUG: No records, returning with error")
            return render(request, "battery/battery_temp_vs_soc.html", ctx)

        # ── 3. Sort ascending by IST timestamp ─────────────────────
        records = sorted(
            records,
            key=lambda r: get_ist_dt(r) or datetime.min.replace(tzinfo=IST)
        )

        # ── 4. Build chart series ──────────────────────────────────
        chart_timestamps = []
        chart_soc        = []
        chart_temp_high  = []
        chart_temp_low   = []
        chart_voltage    = []
        chart_current    = []

        first_fields = None
        first_record = None

        for i, rec in enumerate(records):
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

        print(f"DEBUG: Built {len(chart_timestamps)} chart points")

        if not chart_timestamps:
            ctx["error"] = "Records exist but none have a parseable timestamp."
            print(f"DEBUG: No chart timestamps, returning with error")
            return render(request, "battery/battery_temp_vs_soc.html", ctx)

        # ── 5. Overheat spans (temp > 40 °C) ──────────────────────
        overheat_intervals = []
        total_oh_sec       = 0
        oh_start           = None
        oh_max             = None

        for i, t in enumerate(chart_temp_high):
            if t is not None and t > 40:
                if oh_start is None:
                    oh_start = i
                    oh_max   = t
                else:
                    oh_max = max(oh_max, t)
            else:
                if oh_start is not None:
                    span = (i - oh_start) * 60
                    total_oh_sec += span
                    overheat_intervals.append({
                        "start":    chart_timestamps[oh_start],
                        "end":      chart_timestamps[i - 1],
                        "max_temp": round(oh_max, 1),
                        "duration": _format_duration(span),
                    })
                    oh_start = oh_max = None

        if oh_start is not None:
            span = (len(chart_temp_high) - oh_start) * 60
            total_oh_sec += span
            overheat_intervals.append({
                "start":    chart_timestamps[oh_start],
                "end":      chart_timestamps[-1],
                "max_temp": round(oh_max, 1),
                "duration": _format_duration(span),
            })

        # ── 6. Summary stats ───────────────────────────────────────
        valid_temps = [t for t in chart_temp_high if t is not None]
        valid_soc   = [s for s in chart_soc       if s is not None]

        print(f"DEBUG: valid_temps count={len(valid_temps)}, valid_soc count={len(valid_soc)}")

        stats = None
        if first_fields is None:
            for rec in records:
                fields = extract_fields(rec, vendor)
                if fields["temp_highest"] is not None or fields["temp_lowest"] is not None:
                    first_fields = fields
                    first_record = rec
                    break

        if first_fields:
            t_snap = first_fields["temp_highest"] or first_fields["temp_lowest"]
            stats = {
                "registration_number": reg,
                "spv":            spv,
                "vendor":         vendor,
                "event_datetime": ist_display(first_record) if first_record else "-",
                "date":           date,
                "soc":            first_fields["soc"],
                "temp_highest":   first_fields["temp_highest"],
                "temp_lowest":    first_fields["temp_lowest"],
                "voltage":        first_fields["voltage"],
                "current":        first_fields["current"],
                "soh":            first_fields["soh"],
                "temp_label":     temp_label_str(t_snap),
                "temp_class":     temp_color_class(t_snap),
                "max_temp_seen":  max(valid_temps) if valid_temps else None,
                "min_temp_seen":  min(valid_temps) if valid_temps else None,
                "avg_soc":        round(sum(valid_soc) / len(valid_soc), 1) if valid_soc else None,
                "total_points":   len(chart_timestamps),
                "total_records":  raw.get("count", len(records)),
            }
            print(f"DEBUG: Built stats: temp_highest={stats['temp_highest']}, soc={stats['soc']}")
        else:
            print(f"DEBUG: first_fields is None, no stats built")

        ctx.update({
            "vehicle":                 stats,
            "stats":                   stats,
            "chart_timestamps":        json.dumps(chart_timestamps),
            "chart_soc":               json.dumps(chart_soc),
            "chart_temp_high":         json.dumps(chart_temp_high),
            "chart_temp_low":          json.dumps(chart_temp_low),
            "chart_voltage":           json.dumps(chart_voltage),
            "chart_current":           json.dumps(chart_current),
            "overheat_intervals":      overheat_intervals,
            "total_overheat_duration": _format_duration(total_oh_sec),
        })

        print(f"DEBUG: Final stats={stats is not None}, chart_points={len(chart_timestamps)}")

    except requests.exceptions.ConnectionError as e:
        ctx["error"] = "Could not connect to the API server. Check API_BASE_URL."
        print(f"DEBUG: ConnectionError: {e}")
    except requests.exceptions.Timeout as e:
        ctx["error"] = "API request timed out (>30s). Please try again or contact support."
        print(f"DEBUG: Timeout: {e}")
    except requests.exceptions.HTTPError as e:
        resp = e.response
        code = resp.status_code if resp is not None else "unknown"
        body = resp.text[:300] if resp is not None else ""
        print(f"DEBUG: HTTPError {code}: {body}")
        messages = {
            401: "Auth failed (401) — check API token.",
            403: "Forbidden (403) — token may have expired.",
            404: f"Vehicle '{reg}' not found (404).",
            422: f"Invalid request (422): {body}",
        }
        ctx["error"] = messages.get(code, f"API returned HTTP {code}: {body}")
    except Exception as e:
        ctx["error"] = f"Unexpected error: {str(e)[:200]}"
        print(f"DEBUG: Exception: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()

    template = "battery/battery_temp_vs_soc_embed.html" if is_embed else "battery/battery_temp_vs_soc.html"
    return render(request, template, ctx)


@login_required
def battery_temp_vs_soc_api(request):
    """
    JSON API endpoint for battery data - used by AJAX requests from modals.
    """
    selected_project = request.session.get("selected_project", "ULTRATECH")

    spv_override = request.GET.get("spv", "").strip().upper()
    if spv_override:
        selected_project = spv_override

    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    reg  = request.GET.get("registration_number", "").strip().upper()
    spv  = selected_project
    date = request.GET.get("date", "").strip()

    if not reg or not date:
        return JsonResponse({"error": "Missing registration_number or date"}, status=400)

    if not vendor:
        return JsonResponse({"error": "No vendor configured for this project"}, status=400)

    try:
        api_key = _which_api(spv)
        cols = _columns_for(api_key, vendor)

        if api_key == "bms_raw_parsed":
            raw = fetch_bms_raw_parsed(vendor, spv, reg, date, columns=cols)
        else:
            raw = fetch_bms(vendor, spv, reg, date, columns=cols)

        records = raw.get("data", [])

        if not records:
            return JsonResponse({"error": f"No data found for {reg} on {date}"}, status=404)

        records = sorted(
            records,
            key=lambda r: get_ist_dt(r) or datetime.min.replace(tzinfo=IST)
        )

        chart_timestamps = []
        chart_soc = []
        chart_temp_high = []
        chart_voltage = []
        chart_current = []

        for rec in records:
            fields = extract_fields(rec, vendor)
            label = ist_chart_label(rec)
            if label is None:
                continue

            chart_timestamps.append(label)
            chart_soc.append(fields["soc"])
            chart_temp_high.append(fields["temp_highest"])
            chart_voltage.append(fields["voltage"])
            chart_current.append(fields["current"])

        if not chart_timestamps:
            return JsonResponse({"error": "No valid timestamps in data"}, status=404)

        valid_temps = [t for t in chart_temp_high if t is not None]
        valid_soc = [s for s in chart_soc if s is not None]

        stats = {
            "registration_number": reg,
            "date": date,
            "spv": spv,
            "vendor": vendor,
            "max_temp": max(valid_temps) if valid_temps else None,
            "min_temp": min(valid_temps) if valid_temps else None,
            "avg_soc": round(sum(valid_soc) / len(valid_soc), 1) if valid_soc else None,
            "total_points": len(chart_timestamps),
        }

        return JsonResponse({
            "success": True,
            "stats": stats,
            "chart_timestamps": chart_timestamps,
            "chart_soc": chart_soc,
            "chart_temp_high": chart_temp_high,
            "chart_voltage": chart_voltage,
            "chart_current": chart_current,
        })

    except requests.exceptions.RequestException as e:
        return JsonResponse({"error": f"API error: {str(e)[:200]}"}, status=500)
    except Exception as e:
        return JsonResponse({"error": f"Unexpected error: {str(e)[:200]}"}, status=500)