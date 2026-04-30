import os
import re
import requests
import json
import csv
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST

LOW_SOC_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/low-soc-sessions"

IST = ZoneInfo("Asia/Kolkata")


def _safe_filename_part(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return "unknown"
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", value)


def to_ist(dt_str):
    if not dt_str:
        return "-"
    try:
        dt = datetime.fromisoformat(str(dt_str))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        dt_ist = dt.astimezone(IST)
        return dt_ist.strftime("%d %b %Y, %I:%M %p")
    except Exception:
        return str(dt_str)


def format_duration(duration_val):
    if duration_val is None:
        return "-"
    try:
        if isinstance(duration_val, str):
            parts = duration_val.split(":")
            if len(parts) == 3:
                h, m, s = int(parts[0]), int(parts[1]), int(float(parts[2]))
                return f"{h:02d}:{m:02d}:{s:02d}"
        total_seconds = int(float(duration_val))
        h = total_seconds // 3600
        m = (total_seconds % 3600) // 60
        s = total_seconds % 60
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        return str(duration_val)


def fetch_all_pages(params, timeout=15):
    """Fetch all pages using cursor-based pagination, return flat list of rows."""
    all_rows = []
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN}

    response = requests.get(LOW_SOC_API_URL, params=params, headers=headers, timeout=timeout)
    response.raise_for_status()
    data = response.json()
    all_rows.extend(data.get("data", []))

    pagination = data.get("pagination", {})
    while pagination.get("has_next") and pagination.get("next_cursor"):
        cursor_params = {**params, "cursor": pagination["next_cursor"]}
        resp = requests.get(LOW_SOC_API_URL, params=cursor_params, headers=headers, timeout=timeout)
        resp.raise_for_status()
        page_data = resp.json()
        all_rows.extend(page_data.get("data", []))
        pagination = page_data.get("pagination", {})

    return all_rows


@login_required
def low_soc_report(request):
    selected_project = request.session.get("selected_project", "ULTRATECH")

    mapped_vendors = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = (mapped_vendors[0] if mapped_vendors else "").strip().lower()

    today = datetime.now().date()
    default_start_date = datetime(today.year, 2, 1).date()

    start_date = request.GET.get("start_date", "").strip() or default_start_date.strftime("%Y-%m-%d")
    end_date = request.GET.get("end_date", "").strip() or today.strftime("%Y-%m-%d")
    registration_number = request.GET.get("registration_number", "").strip()
    spv = selected_project
    export_csv = request.GET.get("export_csv", "")

    context = {
        "vendor": vendor,
        "start_date": start_date,
        "end_date": end_date,
        "registration_number": registration_number,
        "spv": spv,
        "data": [],
        "total": 0,
        "error": None,
        "stats": {
            "total_events": "--",
            "most_affected": "--",
            "avg_min_soc": "--",
        },
        "chart_labels": json.dumps([]),
        "chart_min_soc": json.dumps([]),
        "chart_freq_labels": json.dumps([]),
        "chart_freq_counts": json.dumps([]),
    }

    if not vendor:
        context["error"] = f"No vendor mapping configured for project {selected_project}."
        return render(request, "reports/low_soc_report.html", context)

    try:
        params = {"vendor": vendor, "spv": spv}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if registration_number:
            params["registration_number"] = registration_number

        # Fetch all rows via cursor pagination
        rows = fetch_all_pages(params)

        # Enrich rows — format datetimes, duration, normalise min_soc field
        for row in rows:
            row["start_time"] = to_ist(row.get("start_time"))
            row["end_time"] = to_ist(row.get("end_time"))
            row["lowest_soc_time"] = to_ist(row.get("lowest_soc_time"))
            row["duration"] = format_duration(row.get("duration"))

            # New API uses min_soc; normalise to minimum_soc for template compatibility
            if "minimum_soc" not in row or row.get("minimum_soc") is None:
                raw = row.get("min_soc")
                try:
                    row["minimum_soc"] = float(raw) if raw is not None else None
                except (ValueError, TypeError):
                    row["minimum_soc"] = None
            else:
                try:
                    row["minimum_soc"] = float(row["minimum_soc"])
                except (ValueError, TypeError):
                    row["minimum_soc"] = None

        # CSV export
        if export_csv and rows:
            http_response = HttpResponse(content_type="text/csv")
            safe_spv = _safe_filename_part(spv)
            safe_vendor = _safe_filename_part(vendor)
            safe_start = _safe_filename_part(start_date or "default")
            safe_end = _safe_filename_part(end_date or "default")
            filename = f"low_soc_sessions_{safe_spv}_{safe_vendor}_{safe_start}_to_{safe_end}.csv"
            http_response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(http_response)
            writer.writerow([
                "Registration", "SPV", "Vendor",
                "Start Time (IST)", "End Time (IST)", "Duration (HH:MM:SS)",
                "Minimum SOC (%)", "Lowest SOC Time (IST)",
                "Readings Count",
            ])
            for row in rows:
                writer.writerow([
                    row.get("registration_number", ""),
                    row.get("spv", ""),
                    row.get("vendor", ""),
                    row.get("start_time", ""),
                    row.get("end_time", ""),
                    row.get("duration", ""),
                    row.get("minimum_soc", ""),
                    row.get("lowest_soc_time", ""),
                    row.get("readings_count", ""),
                ])
            return http_response

        # Summary stats
        total = len(rows)
        most_affected = "--"
        avg_min_soc = "--"

        if rows:
            reg_counts = Counter(
                r["registration_number"] for r in rows if r.get("registration_number")
            )
            if reg_counts:
                most_affected = reg_counts.most_common(1)[0][0]

            soc_values = [
                r["minimum_soc"] for r in rows if r.get("minimum_soc") is not None
            ]
            if soc_values:
                avg_min_soc = f"{sum(soc_values) / len(soc_values):.1f}"

        # Chart 1 — Min SOC per session sorted ascending (lowest first)
        sorted_rows_by_soc = sorted(
            rows,
            key=lambda r: r["minimum_soc"] if r.get("minimum_soc") is not None else 0,
        )
        chart_labels = [r.get("registration_number", "") for r in sorted_rows_by_soc]
        chart_min_soc = [r["minimum_soc"] for r in sorted_rows_by_soc]

        # Chart 2 — Frequency per vehicle (top 20)
        freq_counter = Counter(
            r["registration_number"] for r in rows if r.get("registration_number")
        )
        top_freq = freq_counter.most_common(20)
        chart_freq_labels = [item[0] for item in top_freq]
        chart_freq_counts = [item[1] for item in top_freq]

        context.update({
            "data": rows,
            "total": total,
            "stats": {
                "total_events": total,
                "most_affected": most_affected,
                "avg_min_soc": avg_min_soc,
            },
            "chart_labels": json.dumps(chart_labels),
            "chart_min_soc": json.dumps(chart_min_soc),
            "chart_freq_labels": json.dumps(chart_freq_labels),
            "chart_freq_counts": json.dumps(chart_freq_counts),
        })

    except requests.exceptions.ConnectionError:
        context["error"] = "Could not connect to the API. Make sure the local server is running."
    except requests.exceptions.Timeout:
        context["error"] = "API request timed out after 15 seconds. Please try again."
    except requests.exceptions.HTTPError as e:
        status_code = e.response.status_code if e.response else "unknown"
        error_detail = ""
        try:
            if e.response and e.response.text:
                error_detail = f" Details: {e.response.text[:200]}"
        except Exception:
            pass
        context["error"] = f"API returned HTTP {status_code}. Please check your filters.{error_detail}"
    except (ValueError, KeyError) as e:
        context["error"] = f"Unexpected response format from API: {str(e)}"
    except Exception as e:
        context["error"] = f"An unexpected error occurred: {str(e)}"

    return render(request, "reports/low_soc_report.html", context)