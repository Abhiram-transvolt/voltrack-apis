import requests
from django.conf import settings
import logging
from collections import Counter

logger = logging.getLogger(__name__)

BASE_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/low-soc-sessions"
TOKEN = settings.VOLTRACK_API_TOKEN

def fetch_low_soc_sessions(**params):
    """
    Fetch low SOC sessions data from the base API.
    
    Args:
        **params: Query parameters to pass to the API (e.g., project, vehicle_search, etc.)
    
    Returns:
        dict: Response data with converted SOC values and pagination info, or None if request fails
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
                
                # Convert SOC fields from string to float
                for record in records:
                    if not isinstance(record, dict):
                        logger.warning(f"Skipping non-dict record: {record}")
                        continue
                    
                    # Convert SOC percentage fields
                    if record.get('start_soc'):
                        try:
                            record['start_soc'] = float(record['start_soc'])
                        except (ValueError, TypeError):
                            logger.warning(f"Could not convert start_soc: {record.get('start_soc')}")
                    
                    if record.get('min_soc'):
                        try:
                            record['min_soc'] = float(record['min_soc'])
                        except (ValueError, TypeError):
                            logger.warning(f"Could not convert min_soc: {record.get('min_soc')}")
                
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
        logger.error(f"Error fetching low SOC sessions data: {str(e)}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in fetch_low_soc_sessions: {str(e)}")
        return None

