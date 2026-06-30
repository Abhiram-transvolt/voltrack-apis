import requests
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

BASE_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/voltage-differential"
TOKEN = settings.VOLTRACK_API_TOKEN
REQ_COLUMNS_LIST='a_max_cell_volt,a_min_cell_volt,b_max_cell_volt,b_min_cell_volt,c_max_cell_volt,c_min_cell_volt'
RAW_PARSED_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/raw-parsed/bms-raw-parsed"
UNIFIED_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/bms/updated"

def fetch_voltage_differentials(**params):
    """
    Fetch voltage differential data from the base API.
    
    Args:
        **params: Query parameters to pass to the API (e.g., spv, registration_number, start_date, end_date, etc.)
    
    Returns:
        dict or list: Response data from the API, or None if request fails
    
    Example:
        response = fetch_voltage_differentials(spv='MBMT', registration_number='MH04LY0115', start_date='2026-03-22', end_date='2026-03-22')
    """
    try:
        headers = {
            'x-api-key': TOKEN,
            'Content-Type': 'application/json'
        }
        
        response = requests.get(
            BASE_API_URL,
            headers=headers,
            params=params,
            timeout=30
        )
        response.raise_for_status()
        
        return response.json()
    
    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching voltage differentials data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in fetch_voltage_differentials: {str(e)}")
        return None


def fetch_voltage_full_day(**params):
    """
    Fetch full-day BMS voltage data from the raw-parsed endpoint (used for NAGPUR/eka).
    """
    try:
        headers = {
            "x-api-key": TOKEN,
            "Content-Type": "application/json",
        }

        params = dict(params)
        params["columns"] = REQ_COLUMNS_LIST

        response = requests.get(
            RAW_PARSED_API_URL,
            headers=headers,
            params=params,
            timeout=60,
        )

        response.raise_for_status()
        return response.json()

    except requests.exceptions.RequestException as exc:
        logger.exception("Failed to fetch full-day voltage data (raw-parsed): %s", exc)
        return None

    except Exception as exc:
        logger.exception("Unexpected error in fetch_voltage_full_day: %s", exc)
        return None


def fetch_voltage_full_day_unified(**params):
    """
    Fetch full-day BMS voltage data from the unified endpoint (used for MBMT/UMT).
    """
    try:
        headers = {
            "x-api-key": TOKEN,
            "Content-Type": "application/json",
        }

        params = dict(params)
        params["columns"] = REQ_COLUMNS_LIST

        response = requests.get(
            UNIFIED_API_URL,
            headers=headers,
            params=params,
            timeout=60,
        )

        response.raise_for_status()
        return response.json()

    except requests.exceptions.RequestException as exc:
        logger.exception("Failed to fetch full-day voltage data (unified): %s", exc)
        return None

    except Exception as exc:
        logger.exception("Unexpected error in fetch_voltage_full_day_unified: %s", exc)
        return None