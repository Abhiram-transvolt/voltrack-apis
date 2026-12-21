import requests
from django.conf import settings
from typing import Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)


# SPV -> vendor for the /analytics/daily-soh endpoints. Keys are upper-cased
# project codes as stored in the session.
SOH_PROJECT_VENDOR_MAP = {
    'ULTRATECH': 'intangles',
    'NAGPUR': 'eka',
    'MBMT': 'eka',
    'UMT': 'eka',
    'STAR_CEMENT': 'propel',
    'JINDAL_STEEL_CEMENT': 'qucev',
}
SOH_DEFAULT_VENDOR = 'intangles'


def get_soh_vendor(spv):
    """Vendor to send alongside an SPV on the daily-SOH endpoints."""
    return SOH_PROJECT_VENDOR_MAP.get(str(spv or '').strip().upper(), SOH_DEFAULT_VENDOR)


class VoltrackAPIService:
    """Service class for making requests to Voltrack API endpoints."""
    
    def __init__(self):
        self.base_url = settings.VOLTRACK_API_BASE_URL
        self.api_token = settings.VOLTRACK_API_TOKEN
        if not self.base_url:
            raise ValueError("VOLTRACK_API_BASE_URL is not configured in settings")
        if not self.api_token:
            raise ValueError("VOLTRACK_API_TOKEN is not configured in settings")
        
        # Remove trailing slash from base_url if present
        self.base_url = self.base_url.rstrip('/')
    
    def get_vehicle_soh_daily(
        self,
        registration_number: Optional[str] = None,
        spv: Optional[str] = None,
        vendor: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        cursor: Optional[str] = None,
        timeout: int = 30
    ) -> Dict[str, Any]:
        """
        Fetch daily SOH (State of Health) data for vehicles with pagination support.
        """
        endpoint = f"{self.base_url}/analytics/vehicle-soh-daily"
        
        # Build query parameters, excluding None values
        params = {}
        if registration_number:
            params['registration_number'] = registration_number
        if spv:
            params['spv'] = spv
        if vendor:
            params['vendor'] = vendor
        if start_date:
            params['start_date'] = start_date
        if end_date:
            params['end_date'] = end_date
        if cursor:
            params['cursor'] = cursor
        
        # Prepare headers with API token
        headers = {
            'x-api-key': self.api_token
        }
        
        try:
            # logger.info(f"Calling Voltrack API: {endpoint} with params: {params}")
            response = requests.get(endpoint, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            
            data = response.json()
            # logger.info(f"Successfully retrieved vehicle SOH data")
            return data
            
        except requests.exceptions.Timeout:
            logger.error(f"Timeout while calling {endpoint}")
            raise
        except requests.exceptions.RequestException as e:
            logger.error(f"Error calling Voltrack API: {str(e)}")
            raise
        except ValueError as e:
            logger.error(f"Invalid JSON response from API: {str(e)}")
            raise

    def get_latest_vehicle_distance(
        self,
        registration_number: Optional[str] = None,
        spv: Optional[str] = None,
        vendor: Optional[str] = None,
        timeout: int = 30
    ) -> Dict[str, Any]:
        """
        Fetch latest vehicle distance data.
        """
        endpoint = f"{self.base_url}/latest-vehicle-distance"
        
        # Build query parameters, excluding None values
        params = {}
        if registration_number:
            params['registration_number'] = registration_number
        if spv:
            params['spv'] = spv
        if vendor:
            params['vendor'] = vendor
        
        # Prepare headers with API token
        headers = {
            'x-api-key': self.api_token
        }
        
        try:
            # logger.info(f"Calling Voltrack API: {endpoint} with params: {params}")
            response = requests.get(endpoint, params=params, headers=headers, timeout=timeout)
            response.raise_for_status()
            
            data = response.json()
            # logger.info(f"Successfully retrieved vehicle distance data")
            return data
            
        except requests.exceptions.Timeout:
            logger.error(f"Timeout while calling {endpoint}")
            raise
        except requests.exceptions.RequestException as e:
            logger.error(f"Error calling Voltrack API: {str(e)}")
            raise
        except ValueError as e:
            logger.error(f"Invalid JSON response from API: {str(e)}")
            raise

    def get_vehicle_soh_daily_new(self, start_date: str, end_date: str, spv: str, cursor: Optional[str] = None, registration_number: Optional[str] = None, limit: Optional[int] = None) -> dict:
        """
        Fetch SOH data from the new /analytics/daily-soh endpoint with pagination support.
        The vendor sent with the SPV comes from SOH_PROJECT_VENDOR_MAP
        (e.g. NAGPUR/MBMT/UMT -> eka, STAR_CEMENT -> propel).
        """
        url = f"{settings.VOLTRACK_API_BASE_URL}/analytics/daily-soh"

        vendor = get_soh_vendor(spv)

        headers = {
            "X-API-Key": settings.VOLTRACK_API_TOKEN,  
        }
        params = {
            "vendor": vendor,
            "spv": spv,
            "start_date": start_date,
            "end_date": end_date,
        }
        if cursor:
            params["cursor"] = cursor
        if registration_number:
            params["registration_number"] = registration_number
        if limit:
            params["limit"] = limit

        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            logger.error("Error fetching new daily SOH data: %s", e)
            raise

    def get_all_vehicle_soh_latest(
        self,
        spv: Optional[str] = None,
        vendor: Optional[str] = None,
        cursor: Optional[str] = None,
        registration_number: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Fetch the latest SOH snapshot list from /analytics/daily-soh/all-soh.
        """
        endpoint = f"{self.base_url}/analytics/daily-soh/all-soh"

        params = {}
        if vendor:
            params['vendor'] = vendor
        if spv:
            params['spv'] = spv
        if cursor:
            params['cursor'] = cursor
        if registration_number:
            params['registration_number'] = registration_number
        if limit:
            params['limit'] = limit

        headers = {
            'x-api-key': self.api_token,
        }

        try:
            response = requests.get(endpoint, params=params, headers=headers, timeout=30)
            response.raise_for_status()

            data = response.json()

            if isinstance(data, dict):
                pagination = data.get('pagination', {}) or {}
                while pagination.get('has_next') and pagination.get('next_cursor'):
                    params['cursor'] = pagination.get('next_cursor')
                    next_response = requests.get(endpoint, params=params, headers=headers, timeout=30)
                    next_response.raise_for_status()
                    next_data = next_response.json()
                    data.setdefault('data', [])
                    data['data'].extend(next_data.get('data', []) if isinstance(next_data, dict) else [])
                    pagination = next_data.get('pagination', {}) if isinstance(next_data, dict) else {}

            return data

        except requests.exceptions.RequestException as e:
            logger.error("Error fetching all SOH data: %s", e)
            raise