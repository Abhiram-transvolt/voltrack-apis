"""
Telemetry Fetcher Service
==========================
Fetches vehicle telemetry data from SmartFastAPI endpoint.
"""

import requests
import logging
from datetime import date, datetime
from typing import List, Dict, Any, Optional
from django.conf import settings
import pandas as pd

logger = logging.getLogger(__name__)


class TelemetryFetcher:
    """Fetches vehicle telemetry data from external API."""
    
    def __init__(self):
        self.base_url = settings.SMARTFASTAPI_DOMAIN
        self.access_key = settings.SMARTFASTAPI_ACCESS_KEY
        
    def fetch_range(
        self, 
        start_date: date, 
        end_date: date, 
        vehicle_no: Optional[str] = None
    ) -> pd.DataFrame:
        """
        Fetch telemetry data for date range.
        
        Args:
            start_date: Start date
            end_date: End date
            vehicle_no: Optional specific vehicle number
            
        Returns:
            DataFrame with columns: vehicle_no, vehicle_id, end_odometer, start_odometer,
                                   soc, battery_temp, gps_speed, gps_location, 
                                   vehicle_status, last_connected, chassis_no
        """
        url = f"{self.base_url}/vehicleiplt/range"
        
        params = {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": end_date.strftime("%Y-%m-%d"),
        }
        
        if vehicle_no:
            params["vehicle_no"] = vehicle_no
            
        headers = {
            "x-api-key": self.access_key,
            "Content-Type": "application/json"
        }
        
        try:
            logger.info(f"Fetching telemetry: {start_date} to {end_date}, vehicle: {vehicle_no or 'all'}")
            response = requests.get(url, params=params, headers=headers, timeout=100)
            response.raise_for_status()
            
            data = response.json()
            
            if not data:
                logger.warning("No telemetry data returned from API")
                return pd.DataFrame()
            
            df = pd.DataFrame(data)
            
            # Parse and clean data
            df = self._clean_telemetry_data(df)
            
            logger.info(f"Fetched {len(df)} telemetry records")
            return df
            
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to fetch telemetry: {e}")
            raise Exception(f"Failed to fetch telemetry data: {str(e)}")
    
    def _clean_telemetry_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Clean and parse telemetry data."""
        if df.empty:
            return df
        
        # Parse timestamp
        df['last_connected'] = pd.to_datetime(df['last_connected'])
        
        # Split GPS location into lat/lon
        if 'gps_location' in df.columns:
            df['gps_location'] = df['gps_location'].astype(str).str.strip()
            gps_split = df['gps_location'].str.split(',', expand=True)
            
            if len(gps_split.columns) >= 2:
                df['lat'] = pd.to_numeric(gps_split[0], errors='coerce')
                df['lon'] = pd.to_numeric(gps_split[1], errors='coerce')
            else:
                df['lat'] = None
                df['lon'] = None
        else:
            df['lat'] = None
            df['lon'] = None
        
        # Ensure numeric columns
        numeric_cols = ['soc', 'end_odometer', 'start_odometer', 'battery_temp', 'gps_speed']
        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')
        
        # Clean vehicle numbers - remove spaces
        if 'vehicle_no' in df.columns:
            df['vehicle_no'] = df['vehicle_no'].astype(str).str.replace(' ', '', regex=False)
        
        # Sort by vehicle and time
        df = df.sort_values(['vehicle_no', 'last_connected']).reset_index(drop=True)
        
        return df
