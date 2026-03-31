import requests
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

BASE_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/battery-voltage"
TOKEN = settings.VOLTRACK_API_TOKEN

def fetch_over_and_under_voltage_data(**params):
    """
    Fetch over and under voltage data from the base API.

    Args:
        **params: Query parameters to pass to the API (e.g., spv, start_date, end_date, registration_number, etc.)
    
    Returns:
        dict: Response data with converted voltage values and pagination info, or None if request fails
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
        
        # Validate and parse response structure
        if isinstance(data, dict):
            # Case 1: Expected pagination structure: {data: [], pagination: {...}}
            if 'data' in data:
                records = data.get('data', [])
                pagination = data.get('pagination', {})
                
                # Validate records is a list
                if not isinstance(records, list):
                    logger.error(f"Expected 'data' to be a list, got {type(records).__name__}")
                    return None
                
                # Convert voltage and current fields from string to float
                for record in records:
                    if not isinstance(record, dict):
                        logger.warning(f"Skipping non-dict record: {record}")
                        continue
                    
                    # Convert voltage fields
                    if record.get('voltage_min'):
                        try:
                            record['voltage_min'] = float(record['voltage_min'])
                        except (ValueError, TypeError):
                            logger.warning(f"Could not convert voltage_min: {record.get('voltage_min')}")
                    
                    if record.get('voltage_max'):
                        try:
                            record['voltage_max'] = float(record['voltage_max'])
                        except (ValueError, TypeError):
                            logger.warning(f"Could not convert voltage_max: {record.get('voltage_max')}")
                    
                    # Convert current fields
                    if record.get('current_min'):
                        try:
                            record['current_min'] = float(record['current_min'])
                        except (ValueError, TypeError):
                            logger.warning(f"Could not convert current_min: {record.get('current_min')}")
                    
                    if record.get('current_max'):
                        try:
                            record['current_max'] = float(record['current_max'])
                        except (ValueError, TypeError):
                            logger.warning(f"Could not convert current_max: {record.get('current_max')}")
                
                return {
                    'data': records,
                    'pagination': pagination
                }
            
            # Case 2: Response is a direct list wrapped in dict (fallback for API variation)
            elif isinstance(data.get('records'), list):
                records = data['records']
                logger.info("API returned 'records' key instead of 'data', handling as records")
                return {
                    'data': records,
                    'pagination': data.get('pagination', {})
                }
            
            # Case 3: Response might be an error response
            elif 'error' in data or 'message' in data:
                error_msg = data.get('error') or data.get('message')
                logger.error(f"API returned error: {error_msg}")
                return None
            
            # Case 4: Empty response
            elif not data:
                logger.info("API returned empty response")
                return {'data': [], 'pagination': {}}
            
            # Case 5: Unknown dict structure
            else:
                logger.error(f"Unexpected response structure (dict keys: {list(data.keys())})")
                return None
        
        # Case 6: Response is a list (API returns data directly)
        elif isinstance(data, list):
            logger.info("API returned data as a list directly")
            return {
                'data': data,
                'pagination': {}
            }
        
        # Case 7: Unknown type
        else:
            logger.error(f"Unexpected response type: {type(data).__name__}")
            return None
    
    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching over/under voltage data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in fetch_over_and_under_voltage_data: {str(e)}")
        return None

