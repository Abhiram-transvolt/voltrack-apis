import os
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

LOW_SOC_API_URL = f"{settings.PROCESSED_API_BASE_URL}/low-soc-sessions"

IST = ZoneInfo("Asia/Kolkata")


def to_ist(dt_str):
    """Convert a datetime string to IST formatted string (no seconds, no IST suffix)."""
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
    """Convert duration (seconds int, or HH:MM:SS string) to HH:MM:SS."""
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


@login_required
def low_soc_report(request):
    vendor = request.GET.get("vendor", "").strip()
    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()
    registration_number = request.GET.get("registration_number", "").strip()
    spv = request.session.get("selected_project", "ULTRATECH")
    page = request.GET.get("page", 1)
    export_csv = request.GET.get("export_csv", "")

    try:
        page = int(page)
        if page < 1:
            page = 1
    except (ValueError, TypeError):
        page = 1

    context = {
        "vendor": vendor,
        "start_date": start_date,
        "end_date": end_date,
        "registration_number": registration_number,
        "spv": spv,
        "page": page,
        "data": [],
        "total": 0,
        "total_pages": 0,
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
        return render(request, "reports/low_soc_report.html", context)

    try:
        # Step 1: First call — vendor + spv (selected project) + optional filters
        initial_params = {"vendor": vendor, "spv": spv}
        if start_date:
            initial_params["start_date"] = start_date
        if end_date:
            initial_params["end_date"] = end_date
        if registration_number:
            initial_params["registration_number"] = registration_number

        header={'x-api-key': settings.PROCESSED_API_TOKEN}    

        initial_response = requests.get(LOW_SOC_API_URL, params=initial_params, headers=header, timeout=15)
        initial_response.raise_for_status()
        initial_data = initial_response.json()
    


        total = initial_data.get("total", 0)
        total_pages = initial_data.get("total_pages", 0)
        page_size = initial_data.get("page_size", 100)

        # Step 2: Use page 1 data or fetch specific page
        if page == 1:
            rows = initial_data.get("data", [])
        else:
            page_params = {**initial_params, "page": page, "page_size": page_size}
            page_response = requests.get(LOW_SOC_API_URL, params=page_params, headers=header, timeout=15)
     
            page_response.raise_for_status()
            rows = page_response.json().get("data", [])

        # Format datetimes and duration in-place
        for row in rows:
            row["start_time"] = to_ist(row.get("start_time"))
            row["end_time"] = to_ist(row.get("end_time"))
            row["lowest_soc_time"] = to_ist(row.get("lowest_soc_time"))
            row["duration"] = format_duration(row.get("duration"))

        # CSV export
        if export_csv and rows:
            response = HttpResponse(content_type="text/csv")
            filename = f"low_soc_sessions_{vendor}_{start_date or 'default'}_to_{end_date or 'default'}.csv"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            writer = csv.writer(response)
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
            return response

        # Summary stats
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

        # Chart 1 — Min SOC per session (sorted by minimum_soc descending, first 25 rows)
        sorted_rows_by_soc = sorted(
            rows,
            key=lambda r: float(r.get("minimum_soc", 0)) if r.get("minimum_soc") is not None else 0,
            reverse=True
        )
        chart_rows = sorted_rows_by_soc[:25]
        chart_labels = [r.get("registration_number", "") for r in chart_rows]
        chart_min_soc = [r.get("minimum_soc") for r in chart_rows]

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
            "total_pages": total_pages,
            "page_size": page_size,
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
        context["error"] = (
            "Could not connect to the API. "
            "Make sure the local server is running on port 9099."
        )
    except requests.exceptions.Timeout:
        context["error"] = "API request timed out after 15 seconds. Please try again."
    except requests.exceptions.HTTPError as e:
        status_code = e.response.status_code if e.response else "unknown"
        error_detail = ""
        try:
            if e.response and e.response.text:
                error_detail = f" Details: {e.response.text[:200]}"
        except:
            pass
        context["error"] = f"API returned HTTP {status_code}. Please check your filters.{error_detail}"
        print(f"HTTPError details: {e}")  # Debug log
    except (ValueError, KeyError) as e:
        context["error"] = f"Unexpected response format from API: {str(e)}"
        print(f"ValueError/KeyError: {e}")  # Debug log
    except Exception as e:
        context["error"] = f"An unexpected error occurred: {str(e)}"
        print(f"Unexpected error: {e}")  # Debug log

    return render(request, "reports/low_soc_report.html", context)