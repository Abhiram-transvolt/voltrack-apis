import requests
from django.conf import settings
import logging
import math
from collections import Counter

logger = logging.getLogger(__name__)

BASE_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/high-temperature"
TOKEN = settings.VOLTRACK_API_TOKEN

def _to_float(value):
    """float(value), or None when it is missing, not a number, or nan/inf."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def fetch_high_temp_alarms(**params):
    """
    Fetch high temperature alarms data from the base API.
    
    Args:
        **params: Query parameters to pass to the API (e.g., project, vehicle_search, etc.)
    
    Returns:
        dict: Response data with converted temperatures and pagination info, or None if request fails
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
        
        data = response.json()
        
        # Convert temperature strings to numbers and parse the response
        if isinstance(data, dict) and 'data' in data:
            # Handle pagination structure: {data: [], pagination: {...}}
            records = data.get('data', [])
            pagination = data.get('pagination', {})
            
            # Convert temperature fields from string to float
            for record in records:
                # Convert main temperature fields
                for field in ('max_temperature', 'min_temperature'):
                    record[field] = _to_float(record.get(field))
                
                # Convert pack-specific temperature fields
                for pack in ['pack_a', 'pack_b', 'pack_c']:
                    max_field = f'max_temp_{pack}'
                    min_field = f'min_temp_{pack}'
                    
                    for field in (max_field, min_field):
                        if field in record:
                            record[field] = _to_float(record[field])
            
            return {
                'data': records,
                'pagination': pagination
            }
        else:
            # Fallback if response structure is different
            logger.warning("Unexpected API response structure")
            return data
    
    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching High Temperature alarms data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in fetch_high_temp_alarms: {str(e)}")
        return None

