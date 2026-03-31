import requests
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings

from ..vendor_spv_list import VENDOR_SPV_LIST
from ..services.dashboard_kpi_services import fetch_fleet_average_temperature

logger = logging.getLogger(__name__)

projects=['ULTRATECH','MBMT','UMT','NAGPUR']


# ============================================================================
# ENERGY EFFICIENCY FETCH
# ============================================================================

def _fetch_energy_efficiency_data(vendor: str, spv: str) -> list:
    url = f"{settings.PROCESSED_API_BASE_URL}/energy-efficiency"
    params = {"vendor": vendor, "spv": spv}
    headers = {}
    if settings.PROCESSED_API_TOKEN:
        headers["x-api-key"] = settings.PROCESSED_API_TOKEN
    try:
        response = requests.get(url, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        return response.json().get("data", [])
    except requests.exceptions.HTTPError as e:
        logger.error(f"[dashboard] Efficiency API HTTP {e.response.status_code} | Response: {e.response.text}")
        return []
    except Exception as e:
        logger.error(f"[dashboard] Efficiency fetch failed for {vendor}/{spv}: {e}")
        return []


# ============================================================================
# BMS FETCH - ALL PAGES FOR ONE VENDOR
# ============================================================================

def _fetch_bms_for_vendor(vendor: str, bms_url: str, bms_headers: dict) -> list:
    """Fetch all BMS pages for a single vendor."""
    all_records = []
    try:
        for page in range(1, 11):
            params = {"vendor": vendor, "page_size": 1000, "page": page}
            response = requests.get(bms_url, headers=bms_headers, params=params, timeout=30)
            response.raise_for_status()
            response_json = response.json()
            all_records.extend(response_json.get("data", []))
            if not response_json.get("pagination", {}).get("has_next"):
                break
    except Exception as e:
        logger.error(f"[dashboard] BMS fetch failed for vendor {vendor}: {e}")
    return all_records


# ============================================================================
# DASHBOARD VIEW
# ============================================================================

@login_required
def dashboard(request):
    context = {}
    
    # Fetch fleet average temperature for yesterday
    try:
        yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
        fleet_temp_data = fetch_fleet_average_temperature(
            projects=projects,
            start_date=yesterday,
            end_date=yesterday
        )
        
        if fleet_temp_data:
            context['fleet_average_temperature'] = fleet_temp_data['fleet_average_temperature']
            context['project_temperatures'] = fleet_temp_data['project_temperatures']
            context['temperature_date'] = fleet_temp_data['date']
        else:
            context['fleet_average_temperature'] = 0
            context['project_temperatures'] = {p: 0 for p in projects}
            context['temperature_date'] = yesterday
    except Exception as e:
        logger.error(f"Error fetching fleet average temperature: {str(e)}")
        context['fleet_average_temperature'] = 0
        context['project_temperatures'] = {p: 0 for p in projects}

    return render(request, "dashboard/dashboard.html", context)