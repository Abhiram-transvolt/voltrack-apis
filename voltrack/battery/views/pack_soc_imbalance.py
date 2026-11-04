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

@login_required
def pack_soc_imbalance_live_api(request):
    """
    Last-24h PackSOCImbalance alerts from the livealerts feed, aggregated to one
    row per vehicle. Backs the "Live Pack SoC Imbalance Alerts" card.
    """
    spv = request.session.get("selected_project", "ULTRATECH")
    if is_coming_soon(spv):
        return JsonResponse({"coming_soon": True})
    vendor_list = VENDOR_SPV_LIST.get(spv, [])
    vendor = vendor_list[0].strip().lower() if vendor_list else ""
    try:
        return JsonResponse(fetch_live_rule_alerts(spv, vendor, "soc_imbalance"))
    except requests.exceptions.RequestException as e:
        logger.warning("pack_soc_imbalance_live_api: livealerts request failed: %s", e)
        return JsonResponse({"success": False, "error": "Live data service is temporarily unavailable. Please try again in a few minutes."}, status=502)
    except Exception as e:
        logger.exception("pack_soc_imbalance_live_api: unexpected error: %s", e)
        return JsonResponse({"success": False, "error": "Something went wrong while loading live data."}, status=500)


@login_required
def pack_soc_imbalance_view(request):
    """
    Renders the Pack SoC Imbalance Dashboard template.
    """
    selected_project = request.session.get("selected_project", "ULTRATECH")
    return render(request, 'battery/pack_soc_imbalance.html', {
        'vendor_spv_list': json.dumps(VENDOR_SPV_LIST),
        'selected_project': selected_project,
        'coming_soon': is_coming_soon(selected_project),
        'pack_c_unavailable': (selected_project or '').upper() in NO_PACK_C_PROJECTS,
    })

@login_required
def pack_soc_imbalance_api(request):
    """
    API endpoint to serve battery pack SoC imbalance data.
    Fetches live data from the Voltrack analytics API.
    """
    # 1. Get SPV from session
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

    if not vendor:
        return JsonResponse({"status": "error", "message": "No vendor configured for this project"}, status=400)

    # 4. Construct API Call
    base_url = getattr(settings, 'VOLTRACK_API_BASE_URL').rstrip('/')
    url = f"{base_url}/analytics/soc-imbalance"
    
    params = {
        "vendor": vendor,
        "spv": spv,
        "start_date": start_date,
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

        # Map external API schema to frontend expectations
        mapped_data = []
        for row in raw_data:
            max_soc = row.get("max_soc") or 0
            min_soc = row.get("min_soc") or 0
            
            diff = row.get("soc_pack_diff")
            if diff is None:
                diff = max_soc - min_soc if (max_soc and min_soc) else 0
                
            diff = round(diff, 2)
            
            mapped_data.append({
                "registration_number": row.get("registration_number", "Unknown"),
                "dt": row.get("diff_time") or row.get("dt", ""),
                "pack_a_soc": row.get("pack_a_soc"),
                "pack_b_soc": row.get("pack_b_soc"),
                "pack_c_soc": row.get("pack_c_soc"),
                "max_soc": max_soc,
                "min_soc": min_soc,
                "soc_pack_diff": diff,
                "max_imbalance_pack": row.get("max_imbalance_pack"),
                # We'll calculate the exact status correctly on frontend based on configurable thresholds
                # But we pass along the raw diff and API status.
                "status": row.get("status", "IMBALANCED" if diff >= 5 else "BALANCED"),
            })
            
        return JsonResponse({"status": "success", "data": mapped_data})
            
    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to fetch pack SoC imbalance data: {str(e)}")
        return JsonResponse({
            "status": "error",
            "message": "Failed to fetch data from the analytics API"
        }, status=500)
