import requests
from django.conf import settings
import logging

logger = logging.getLogger(__name__)


class TwinsAPIService:
    """Service to fetch data from Twins API"""
    
    def __init__(self):
        self.base_url = settings.TWINS_API_URL
        self.token = settings.TWINS_API_TOKEN
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json"
        }
    
    def get_latest_point(self, vendor, limit=1):
        """
        Fetch the latest point for a specific vendor
        
        Args:
            vendor (str): Vendor name (e.g., 'iplt')
            limit (int): Number of points to fetch (default: 1)
            
        Returns:
            dict: Response from Twins API containing vehicle data
            None: If request fails
        """
        try:
            url = f"{self.base_url}/latest_points"
            params = {
                "limit": limit,
                "vendor": vendor
            }
            
            response = requests.get(url, headers=self.headers, params=params, timeout=30)
            response.raise_for_status()
            
            data = response.json()
            logger.info(f"Successfully fetched data for vendor: {vendor}, total vehicles: {data.get('total_vehicles', 0)}")
            return data
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Error fetching data from Twins API: {str(e)}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error in get_latest_point: {str(e)}")
            return None
