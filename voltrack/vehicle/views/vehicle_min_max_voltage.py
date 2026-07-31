import os
import requests
import json
import csv
from collections import defaultdict
from django.shortcuts import render
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings

# ── New API endpoint ───────────────────────────────────────────────────────────
BATTERY_VOLTAGES_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/battery-voltage"


def safe_avg(*values):
    """Return average of non-None values, or None if all are None."""
    valid = [v for v in values if v is not None]
    return round(sum(valid) / len(valid), 3) if valid else None


def _float(val):
    """Safely cast a value to float, returning None on failure."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def compute_pack_stats(row):
    """
    Build per-pack breakdown and cross-pack averages from a new-API row.

    New API field names:
      voltage   : {a,b,c}_voltage_min / {a,b,c}_voltage_max
      cell volt : {a,b,c}_cell_voltage_minimum / {a,b,c}_cell_voltage_maximum
      fallback  : top-level voltage_min / voltage_max (when no per-pack data)
    Temperature fields are not present in the new API.
    """
    packs = []
    pack_keys = ['a', 'b', 'c']

    for pk in pack_keys:
        v_min  = _float(row.get(f'{pk}_voltage_min'))
        v_max  = _float(row.get(f'{pk}_voltage_max'))
        cv_min = _float(row.get(f'{pk}_cell_voltage_minimum'))   # ← new name
        cv_max = _float(row.get(f'{pk}_cell_voltage_maximum'))   # ← new name

        if any(x is not None for x in [v_min, v_max, cv_min, cv_max]):
            packs.append({
                'name':         pk.upper(),
                'voltage_min':  v_min,
                'voltage_max':  v_max,
                'cell_volt_min': cv_min,
                'cell_volt_max': cv_max,
                'temp_min':     None,   # not in new API
                'temp_max':     None,   # not in new API
            })

    # Fallback: use top-level voltage_min / voltage_max when no per-pack data
    if not packs:
        v_min = _float(row.get('voltage_min'))
        v_max = _float(row.get('voltage_max'))
        if v_min is not None or v_max is not None:
            packs.append({
                'name':         'PACK',
                'voltage_min':  v_min,
                'voltage_max':  v_max,
                'cell_volt_min': None,
                'cell_volt_max': None,
                'temp_min':     None,
                'temp_max':     None,
            })

    # Cross-pack aggregates
    all_v_min  = [p['voltage_min']   for p in packs if p['voltage_min']   is not None]
    all_v_max  = [p['voltage_max']   for p in packs if p['voltage_max']   is not None]
    all_cv_min = [p['cell_volt_min'] for p in packs if p['cell_volt_min'] is not None]
    all_cv_max = [p['cell_volt_max'] for p in packs if p['cell_volt_max'] is not None]

    avg_v_min  = round(sum(all_v_min)  / len(all_v_min),  2) if all_v_min  else None
    avg_v_max  = round(sum(all_v_max)  / len(all_v_max),  2) if all_v_max  else None
    avg_cv_min = round(sum(all_cv_min) / len(all_cv_min), 4) if all_cv_min else None
    avg_cv_max = round(sum(all_cv_max) / len(all_cv_max), 4) if all_cv_max else None

    # Voltage delta: widest spread across all packs (max of all maxes − min of all mins)
    delta = None
    if all_v_max and all_v_min:
        delta = round(max(all_v_max) - min(all_v_min), 2)

    return {
        'packs':            packs,
        'avg_voltage_min':  avg_v_min,
        'avg_voltage_max':  avg_v_max,
        'avg_cell_volt_min': avg_cv_min,
        'avg_cell_volt_max': avg_cv_max,
        'avg_temp_min':     None,   # not in new API
        'avg_temp_max':     None,   # not in new API
        'voltage_delta':    delta,
    }


def build_range_chart_data(enriched):
    vehicle_mins  = defaultdict(list)
    vehicle_maxes = defaultdict(list)

    for r in enriched:
        reg = r.get('registration_number', '')
        if not reg:
            continue
        for p in r.get('packs', []):
            if p.get('voltage_min') is not None:
                vehicle_mins[reg].append(p['voltage_min'])
            if p.get('voltage_max') is not None:
                vehicle_maxes[reg].append(p['voltage_max'])
        # If no packs, fall back to top-level fields
        if not r.get('packs'):
            for field in ['voltage_min']:
                v = _float(r.get(field))
                if v is not None:
                    vehicle_mins[reg].append(v)
            for field in ['voltage_max']:
                v = _float(r.get(field))
                if v is not None:
                    vehicle_maxes[reg].append(v)

    result = []
    all_regs = sorted(set(list(vehicle_mins.keys()) + list(vehicle_maxes.keys())))
    for reg in all_regs:
        mins  = vehicle_mins.get(reg,  [])
        maxes = vehicle_maxes.get(reg, [])
        v_min = round(min(mins),  2) if mins  else None
        v_max = round(max(maxes), 2) if maxes else None
        delta = round(v_max - v_min, 2) if (v_min is not None and v_max is not None) else None
        result.append({'reg': reg, 'v_min': v_min, 'v_max': v_max, 'delta': delta})

    result.sort(key=lambda x: x['delta'] or 0, reverse=True)
    return result


def _fetch_all_pages(params, headers, timeout=15):
    """
    Fetch all cursor-paginated pages from the new API.
    New API pagination: {"next_cursor": "...", "has_next": true/false}
    Collects and returns all rows across pages.
    """
    rows = []
    cursor = None

    while True:
        p = dict(params)
        if cursor:
            p['cursor'] = cursor

        resp = requests.get(BATTERY_VOLTAGES_API_URL, params=p, headers=headers, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()

        page_rows = data.get('data', [])
        rows.extend(page_rows)

        pagination = data.get('pagination', {})
        if not pagination.get('has_next'):
            break
        cursor = pagination.get('next_cursor')
        if not cursor:
            break

    return rows


@login_required
def vehicle_min_max_voltage(request):
    start_date = request.GET.get("start_date", "").strip()
    end_date   = request.GET.get("end_date", "").strip()
    spv        = request.session.get("selected_project", "ULTRATECH")
    export_csv = request.GET.get("export_csv", "")

    # Derive vendor from SPV so the correct data is fetched for each project
    SPV_VENDOR_MAP = {
        "ULTRATECH": "intangles",
        "MBMT": "intangles",
        "UMT": "intangles",
        "NAGPUR": "eka",
        "VECV": "intangles",  # Add VECV
    }
    vendor = SPV_VENDOR_MAP.get(spv.upper(), "intangles")

    # New API uses cursor pagination — no page param needed in the view
    context = {
        "vendor":     vendor,
        "start_date": start_date,
        "end_date":   end_date,
        "spv":        spv,
        "data":       [],
        "total":      0,
        "error":         None,
        "stats": {
            "total_vehicles":  "--",
            "avg_voltage_min": "--",
            "avg_voltage_max": "--",
            "critical_count":  "--",
        },
        "chart_range_data":   json.dumps([]),
        "chart_delta_labels": json.dumps([]),
        "chart_delta_values": json.dumps([]),
        "chart_temp_labels":  json.dumps([]),
        "chart_temp_min":     json.dumps([]),
        "chart_temp_max":     json.dumps([]),
        "vehicle_pack_data":  json.dumps({}),
        "date_mismatch":      False,
        "actual_data_date":   "",
    }

    if not start_date or not end_date:
        return render(request, "vehicle/vehicle_min_max_voltage.html", context)

    if start_date > end_date:
        start_date, end_date = end_date, start_date
        context["start_date"] = start_date
        context["end_date"]   = end_date

    headers = {'x-api-key': settings.PROCESSED_API_TOKEN}

    try:
        params = {
            "vendor":     vendor,
            "spv":        spv,
            "start_date": start_date,
            "end_date":   end_date,
        }

        # Fetch all cursor-paginated results
        rows = _fetch_all_pages(params, headers)

        # ── DATE MISMATCH CHECK ──────────────────────────────────────────────
        # New API correctly filters by start_date/end_date, so we only warn
        # if the returned "dt" values genuinely differ from what was requested.
        date_mismatch    = False
        actual_data_date = ""
        if rows:
            dates_in_response = set(r.get("dt", "") for r in rows if r.get("dt"))
            # Only flag a mismatch when ALL returned rows fall outside the
            # requested range (i.e. the API fell back to latest data and
            # ignored the date filter).
            if dates_in_response and not any(start_date <= d <= end_date for d in dates_in_response):
                date_mismatch    = True
                actual_data_date = sorted(dates_in_response)[-1]

        context["date_mismatch"]    = date_mismatch
        context["actual_data_date"] = actual_data_date

        if not rows:
            return render(request, "vehicle/vehicle_min_max_voltage.html", context)

        # Normalise: map new field "dt" → "date" so the template stays unchanged
        for row in rows:
            if "dt" in row and "date" not in row:
                row["date"] = row["dt"]

        # Enrich rows with computed pack stats
        enriched = [{**row, **compute_pack_stats(row)} for row in rows]

        # ── CSV Export ───────────────────────────────────────────────────────
        if export_csv:
            response = HttpResponse(content_type="text/csv")
            date_label = start_date if start_date == end_date else f"{start_date}_to_{end_date}"
            filename = f"battery_voltages_{vendor}_{date_label}.csv"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(response)
            writer.writerow([
                "Date", "Registration", "SPV", "Vendor",
                "Avg Voltage Min (V)", "Avg Voltage Max (V)", "Voltage Delta (V)",
                "Avg Cell Volt Min (V)", "Avg Cell Volt Max (V)",
                "Avg Temp Min (°C)", "Avg Temp Max (°C)",
            ])
            for row in enriched:
                writer.writerow([
                    row.get("date", ""),
                    row.get("registration_number", ""),
                    row.get("spv", ""),
                    row.get("vendor", ""),
                    row.get("avg_voltage_min", ""),
                    row.get("avg_voltage_max", ""),
                    row.get("voltage_delta", ""),
                    row.get("avg_cell_volt_min", ""),
                    row.get("avg_cell_volt_max", ""),
                    row.get("avg_temp_min", ""),
                    row.get("avg_temp_max", ""),
                ])
            return response

        # ── Summary stats ────────────────────────────────────────────────────
        v_mins  = [r['avg_voltage_min'] for r in enriched if r.get('avg_voltage_min') is not None]
        v_maxes = [r['avg_voltage_max'] for r in enriched if r.get('avg_voltage_max') is not None]

        CRITICAL_DELTA_THRESHOLD = 20
        critical_count    = sum(1 for r in enriched if r.get('voltage_delta') and r['voltage_delta'] > CRITICAL_DELTA_THRESHOLD)
        overall_avg_v_min = round(sum(v_mins)  / len(v_mins),  1) if v_mins  else None
        overall_avg_v_max = round(sum(v_maxes) / len(v_maxes), 1) if v_maxes else None

        range_data = build_range_chart_data(enriched)

        sorted_by_delta    = sorted(enriched, key=lambda r: r.get('voltage_delta') or 0, reverse=True)
        chart_delta_labels = [r.get("registration_number", "") for r in sorted_by_delta[:25]]
        chart_delta_values = [r.get("voltage_delta") for r in sorted_by_delta[:25]]

        sorted_by_temp      = sorted(enriched, key=lambda r: r.get('avg_temp_max') or 0, reverse=True)
        chart_temp_labels   = [r.get("registration_number", "") for r in sorted_by_temp[:25]]
        chart_temp_min_vals = [r.get("avg_temp_min") for r in sorted_by_temp[:25]]
        chart_temp_max_vals = [r.get("avg_temp_max") for r in sorted_by_temp[:25]]

        context.update({
            "data":        enriched,
            "total":       len(enriched),
            # Keep total_pages / page in context so template pagination block renders nothing
            "total_pages": 1,
            "page":        1,
            "stats": {
                "total_vehicles":  len(enriched),
                "avg_voltage_min": overall_avg_v_min,
                "avg_voltage_max": overall_avg_v_max,
                "critical_count":  critical_count,
            },
            "chart_range_data":   json.dumps(range_data),
            "chart_delta_labels": json.dumps(chart_delta_labels),
            "chart_delta_values": json.dumps(chart_delta_values),
            "chart_temp_labels":  json.dumps(chart_temp_labels),
            "chart_temp_min":     json.dumps(chart_temp_min_vals),
            "chart_temp_max":     json.dumps(chart_temp_max_vals),
            "vehicle_pack_data":  json.dumps({
                row.get('registration_number', ''): {
                    'date':             row.get('date', ''),
                    'avg_voltage_min':  row.get('avg_voltage_min'),
                    'avg_voltage_max':  row.get('avg_voltage_max'),
                    'voltage_delta':    row.get('voltage_delta'),
                    'avg_cell_volt_min': row.get('avg_cell_volt_min'),
                    'avg_cell_volt_max': row.get('avg_cell_volt_max'),
                    'packs':            row.get('packs', []),
                }
                for row in enriched if row.get('registration_number')
            }),
        })

    except requests.exceptions.ConnectionError:
        context["error"] = "Could not connect to the API. Make sure the server is running."
    except requests.exceptions.Timeout:
        context["error"] = "API request timed out after 15 seconds. Please try again."
    except requests.exceptions.HTTPError as e:
        status_code  = e.response.status_code if e.response else "unknown"
        error_detail = ""
        try:
            if e.response and e.response.text:
                error_detail = f" Details: {e.response.text[:200]}"
        except Exception:
            pass
        context["error"] = f"API returned HTTP {status_code}.{error_detail}"
    except (ValueError, KeyError) as e:
        context["error"] = f"Unexpected response format from API: {str(e)}"
    except Exception as e:
        context["error"] = f"An unexpected error occurred: {str(e)}"

    return render(request, "vehicle/vehicle_min_max_voltage.html", context)