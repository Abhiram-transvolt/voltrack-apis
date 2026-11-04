import json
import requests
import logging
from datetime import datetime, timedelta
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.conf import settings
from dashboard.vendor_spv_list import VENDOR_SPV_LIST
from dashboard.services.live_rule_alerts_service import fetch_live_rule_alerts
from reports.views.voltage_differential_report import is_coming_soon, NO_PACK_C_PROJECTS

logger = logging.getLogger(__name__)


def _parse_record_date(value):
    if not value:
        return None

    value = str(value).strip()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return datetime.strptime(value[:10], "%d-%m-%Y").date()
        except ValueError:
            return None


@login_required
def pack_voltage_imbalance_live_api(request):
    """
    Last-24h PackVoltageImbalance alerts from the livealerts feed, aggregated to
    one row per vehicle. Backs the "Live Pack Voltage Imbalance Alerts" card.
    """
    spv = request.session.get("selected_project", "ULTRATECH")
    if is_coming_soon(spv):
        return JsonResponse({"coming_soon": True})
    vendor_list = VENDOR_SPV_LIST.get(spv, [])
    vendor = vendor_list[0].strip().lower() if vendor_list else ""
    try:
        return JsonResponse(fetch_live_rule_alerts(spv, vendor, "voltage_imbalance"))
    except requests.exceptions.RequestException as e:
        logger.warning("pack_voltage_imbalance_live_api: livealerts request failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("pack_voltage_imbalance_live_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)


@login_required
def pack_voltage_imbalance_view(request):
    """
    Renders the Pack Voltage Imbalance Dashboard template.
    """
    selected_project = request.session.get("selected_project", "ULTRATECH")
    return render(request, 'battery/pack_voltage_imbalance.html', {
        'vendor_spv_list': json.dumps(VENDOR_SPV_LIST),
        'selected_project': selected_project,
        'coming_soon': is_coming_soon(selected_project),
        'pack_c_unavailable': (selected_project or '').upper() in NO_PACK_C_PROJECTS,
    })

@login_required
def pack_voltage_imbalance_api(request):
    """
    API endpoint to serve battery pack voltage imbalance data.
    Fetches live data from the Voltrack analytics API.
    """
    # 1. Get SPV from session (middleware handles this globally)
    selected_project = request.session.get("selected_project", "ULTRATECH")
    if is_coming_soon(selected_project):
        return JsonResponse({"coming_soon": True})
    spv = selected_project

    # 2. Derive Vendor from SPV
    vendor_list = VENDOR_SPV_LIST.get(selected_project, [])
    vendor = vendor_list[0].lower() if vendor_list else ""

    # 3. Get dates from request (default to last 24 hours if not provided)
    end_date = request.GET.get('end_date')
    start_date = request.GET.get('start_date')
    
    if not end_date:
        end_date = datetime.now().strftime('%Y-%m-%d')
    if not start_date:
        start_date = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')

    try:
        requested_start = datetime.strptime(start_date, '%Y-%m-%d').date()
        requested_end = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        return JsonResponse({
            "status": "error",
            "message": "Invalid date format. Use YYYY-MM-DD for start_date and end_date.",
        }, status=400)

    upstream_start_date = (requested_start - timedelta(days=1)).strftime('%Y-%m-%d')

    if not vendor:
        return JsonResponse({"status": "error", "message": "No vendor configured for this project"}, status=400)

    # 4. Construct API Call
    base_url = getattr(settings, 'VOLTRACK_API_BASE_URL').rstrip('/')
    url = f"{base_url}/analytics/pack-voltage-imbalance"
    
    params = {
        "vendor": vendor,
        "spv": spv,
        "start_date": upstream_start_date,
        "end_date": end_date,
    }
    
    reg_no = request.GET.get('registration_number')
    if reg_no:
        params['registration_number'] = reg_no

    headers = {}
    if hasattr(settings, 'VOLTRACK_API_TOKEN'):
        headers["X-API-KEY"] = settings.VOLTRACK_API_TOKEN

    try:
        response = requests.get(url, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        
        api_data = response.json()
        print(f"DEBUG: Successfully fetched from external API. Data: {str(api_data)[:200]}...")
        
        # Extract the raw data list
        if isinstance(api_data, list):
            raw_data = api_data
        elif isinstance(api_data, dict) and "data" in api_data:
            raw_data = api_data["data"]
            
            # Follow cursor pagination if present
            next_cursor = api_data.get('pagination', {}).get('next_cursor')
            while next_cursor:
                cursor_params = {**params, 'cursor': next_cursor}
                try:
                    page_response = requests.get(url, params=cursor_params, headers=headers, timeout=30)
                    page_response.raise_for_status()
                    page_data = page_response.json()
                    raw_data.extend(page_data.get('data', []))
                    next_cursor = page_data.get('pagination', {}).get('next_cursor')
                except Exception as e:
                    logger.error(f"Error fetching cursor page: {e}")
                    break
        else:
            raw_data = []

        raw_data = [
            row for row in raw_data
            if (
                (record_date := _parse_record_date(
                    row.get("diff_time") or row.get("dt") or row.get("date")
                )) is None
                or requested_start <= record_date <= requested_end
            )
        ]

        # Map external API schema to frontend expectations
        mapped_data = []
        for row in raw_data:
            max_v = row.get("max_voltage") or 0
            min_v = row.get("min_voltage") or 0
            
            diff = row.get("voltage_pack_diff")
            if diff is None:
                diff = row.get("voltage_diff")
            if diff is None:
                diff = max_v - min_v if (max_v and min_v) else 0
                
            diff = round(diff, 2)
            
            mapped_data.append({
                "registration_number": row.get("registration_number", "Unknown"),
                "dt": row.get("diff_time") or row.get("dt", ""),
                "pack_a_voltage": row.get("pack_a_voltage"),
                "pack_b_voltage": row.get("pack_b_voltage"),
                "pack_c_voltage": row.get("pack_c_voltage"),
                "max_voltage": max_v,
                "min_voltage": min_v,
                "voltage_pack_diff": diff,
                "max_imbalance_pack": row.get("max_imbalance_pack"),
                "status": row.get("status", "IMBALANCED" if diff >= 10 else "BALANCED"),
            })
            
        return JsonResponse({"status": "success", "data": mapped_data})
            
    except requests.exceptions.RequestException as e:
        print(f"DEBUG: Failed to fetch from external API. Error: {e}")
        logger.error(f"Failed to fetch pack voltage imbalance data: {str(e)}")
        return JsonResponse({
            "status": "error",
            "message": "Failed to fetch data from the analytics API"
        }, status=500)
2