import requests
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

RAW_PARSED_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/raw-parsed/bms-raw-parsed"
UNIFIED_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/bms/updated"
TOKEN = settings.VOLTRACK_API_TOKEN


def fetch_fullday_raw_parsed(columns, **params):
    """
    Fetch full-day BMS data from the raw-parsed endpoint with a given column list.

    Args:
        columns (str): Comma-separated column names to request.
        **params: Query parameters (spv, registration_number, start_date, end_date, etc.)

    Returns:
        dict or None
    """
    try:
        headers = {"x-api-key": TOKEN, "Content-Type": "application/json"}
        p = dict(params)
        p["columns"] = columns
        response = requests.get(RAW_PARSED_API_URL, headers=headers, params=p, timeout=60)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as exc:
        logger.exception("Failed to fetch full-day data (raw-parsed): %s", exc)
        return None
    except Exception as exc:
        logger.exception("Unexpected error in fetch_fullday_raw_parsed: %s", exc)
        return None


def fetch_fullday_unified(columns, **params):
    """
    Fetch full-day BMS data from the unified endpoint with a given column list.

    Args:
        columns (str): Comma-separated column names to request.
        **params: Query parameters (spv, registration_number, start_date, end_date, etc.)

    Returns:
        dict or None
    """
    try:
        headers = {"x-api-key": TOKEN, "Content-Type": "application/json"}
        p = dict(params)
        p["columns"] = columns
        response = requests.get(UNIFIED_API_URL, headers=headers, params=p, timeout=60)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as exc:
        logger.exception("Failed to fetch full-day data (unified): %s", exc)
        return None
    except Exception as exc:
        logger.exception("Unexpected error in fetch_fullday_unified: %s", exc)
        return None
