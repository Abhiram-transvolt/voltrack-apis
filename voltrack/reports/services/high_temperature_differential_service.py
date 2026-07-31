import requests
from django.conf import settings
import logging
from collections import Counter
from reports.services.bms_fullday_service import fetch_fullday_raw_parsed, fetch_fullday_unified

logger = logging.getLogger(__name__)

BASE_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/temperature-differential"
TOKEN = settings.VOLTRACK_API_TOKEN
TEMPERATURE_COLUMNS = (
    'a_cell_temperature_highest,a_cell_temperature_lowest,'
    'b_cell_temperature_highest,b_cell_temperature_lowest,'
    'c_cell_temperature_highest,c_cell_temperature_lowest'
)

def fetch_temperature_differentials(**params):
    """
    Fetch temperature differential data from the base API.
    
    Args:
        **params: Query parameters to pass to the API (e.g., project, vehicle_search, etc.)
    
    Returns:
        dict: Response data from the API, or None if request fails
    
    Example:
        response = fetch_soc_jumps_and_drops(project='MBMT', vehicle_search='MH18BZ3028')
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
        logger.error(f"Error fetching temperature differential data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in fetch_temperature_differentials: {str(e)}")
        return None


def fetch_temperature_full_day(**params):
    """Fetch full-day BMS temperature data from the raw-parsed endpoint (used for NAGPUR/eka)."""
    return fetch_fullday_raw_parsed(TEMPERATURE_COLUMNS, **params)


def fetch_temperature_full_day_unified(**params):
    """Fetch full-day BMS temperature data from the unified endpoint (used for MBMT/UMT)."""
    return fetch_fullday_unified(TEMPERATURE_COLUMNS, **params)
