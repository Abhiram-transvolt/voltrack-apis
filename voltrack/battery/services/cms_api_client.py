"""
CMS (Charger Management System) API Client
===========================================
Fetches energy consumption data from the CMS API endpoint.

Configuration via environment variables:
    CMS_API_BASE_URL: CMS API endpoint URL
    CMS_API_DEPOT_ID: Depot ID for authentication
    CMS_API_TOKEN: Authentication token
    CMS_API_TIMEOUT: Request timeout in seconds (default: 30)
"""

import logging
import requests
import os
from typing import Dict, Any, Optional, List
import pandas as pd
from datetime import datetime, date

# logger = logging.getLogger(__name__)


class CMSAPIClient:
    """Client for fetching data from CMS API."""
    
    # API Configuration from environment variables
    BASE_URL = os.environ.get('CMS_API_BASE_URL')
    DEPOT_ID = int(os.environ.get('CMS_API_DEPOT_ID', 0))
    TOKEN = os.environ.get('CMS_API_TOKEN')
    
    # Request timeout in seconds
    TIMEOUT = int(os.environ.get('CMS_API_TIMEOUT', '30'))
    
    @staticmethod
    def fetch_depot_data(report_name: str = "depot") -> Dict[str, Any]:
        """
        Fetch data from CMS API.
        
        Args:
            report_name: Report name to fetch (default: "depot")
            
        Returns:
            Dictionary with API response data
            
        Raises:
            ValueError: If required credentials are not configured
            Exception: If API request fails
        """
        # Validate required credentials
        if not CMSAPIClient.TOKEN:
            raise ValueError("CMS_API_TOKEN environment variable is not set")
        if not CMSAPIClient.BASE_URL:
            raise ValueError("CMS_API_BASE_URL environment variable is not set")
        
        try:
            headers = {
                "depoId": str(CMSAPIClient.DEPOT_ID),
                "token": CMSAPIClient.TOKEN,
                "Content-Type": "application/json"
            }
            
            body = {
                "reportName": report_name
            }
            
            # logger.info(f"Fetching CMS data for report: {report_name}")
            
            response = requests.post(
                CMSAPIClient.BASE_URL,
                headers=headers,
                json=body,
                timeout=CMSAPIClient.TIMEOUT
            )
            
            response.raise_for_status()
            
            data = response.json()
            # logger.info(f"Successfully fetched CMS data")
            
            return data
            
        except requests.exceptions.Timeout:
            # logger.error("CMS API request timed out")
            raise Exception("CMS API request timed out")
        except requests.exceptions.ConnectionError:
            # logger.error("Failed to connect to CMS API")
            raise Exception("Failed to connect to CMS API")
        except requests.exceptions.HTTPError as e:
            # logger.error(f"CMS API returned error: {e.response.status_code}")
            # logger.error(f"Response body: {e.response.text}")
            raise Exception(f"CMS API error: {e.response.status_code} - {e.response.text}")
        except Exception as e:
            # logger.error(f"Error fetching CMS data: {e}")
            raise Exception(f"Failed to fetch CMS data: {str(e)}")
    
    @staticmethod
    def parse_charging_sessions(api_response: Dict[str, Any]) -> pd.DataFrame:
        """
        Parse CMS API response into DataFrame with charging sessions and energy data.
        
        Expected response structure may vary, this handles common formats:
        - Direct list of records
        - Records nested under 'data' key
        - Records nested under 'sessions' key
        
        Args:
            api_response: Raw API response dictionary
            
        Returns:
            DataFrame with columns: registration_number, energy_kwh, charging_start, charging_end, etc.
        """
        try:
            records = []
            
            # Extract records from various possible response structures
            if isinstance(api_response, list):
                records = api_response
            elif isinstance(api_response, dict):
                if 'data' in api_response:
                    records = api_response['data'] if isinstance(api_response['data'], list) else [api_response['data']]
                elif 'sessions' in api_response:
                    records = api_response['sessions'] if isinstance(api_response['sessions'], list) else [api_response['sessions']]
                elif 'records' in api_response:
                    records = api_response['records'] if isinstance(api_response['records'], list) else [api_response['records']]
                else:
                    # Assume single record
                    records = [api_response]
            
            if not records:
                # logger.warning("No records found in CMS API response")
                return pd.DataFrame()
            
            # Parse records
            parsed_records = []
            for record in records:
                if not isinstance(record, dict):
                    continue
                
                try:
                    energy_kwh = CMSAPIClient._parse_energy_value(record)
                    soc_gain = record.get('soc_gain') or 0
                    
                    # Calculate SOC/kWh (energy efficiency metric)
                    soc_per_kwh = None
                    if energy_kwh and energy_kwh > 0 and soc_gain and soc_gain > 0:
                        soc_per_kwh = soc_gain / energy_kwh
                    
                    parsed_record = {
                        'registration_number': record.get('vehicle_license_plate') or record.get('registration_number') or record.get('vehicle_no') or record.get('vehicleNo'),
                        'energy_kwh': energy_kwh,
                        'soc_gain': float(soc_gain) if soc_gain else 0,
                        'soc_per_kwh': soc_per_kwh,
                        'start_soc': record.get('start_soc'),
                        'end_soc': record.get('end_soc'),
                        'charging_start': record.get('start_timestamp') or record.get('charging_start') or record.get('startTime') or record.get('start_time'),
                        'charging_end': record.get('end_timestamp') or record.get('charging_end') or record.get('endTime') or record.get('end_time'),
                        'charger_id': record.get('charger_id') or record.get('chargerId') or record.get('charge_box_id'),
                        'session_id': record.get('session_id') or record.get('sessionId') or record.get('depot_transaction_pk'),
                        'status': record.get('validation') or record.get('status'),
                        'duration_minutes': record.get('duration'),
                        'raw_data': record
                    }
                    parsed_records.append(parsed_record)
                except Exception as e:
                    # logger.warning(f"Error parsing CMS record: {e}")
                    continue
            
            df = pd.DataFrame(parsed_records)
            # logger.info(f"Parsed {len(df)} charging sessions from CMS")
            
            return df
            
        except Exception as e:
            # logger.error(f"Error parsing CMS response: {e}")
            return pd.DataFrame()
    
    @staticmethod
    def _parse_energy_value(record: Dict[str, Any]) -> Optional[float]:
        """
        Extract energy value from CMS record.
        
        Handles various possible field names and formats.
        """
        # Try common field names (prioritize 'energy' which is in the actual response)
        for field in ['energy', 'Energy', 'energy_kwh', 'energyKWh', 'energy_consumed', 'energyConsumed',
                      'charged_energy', 'chargedEnergy', 'connector2_energy', 'connector1_energy',
                      'total_energy', 'totalEnergy', 'selfEnergy']:
            if field in record and record[field] is not None:
                try:
                    value = float(record[field])
                    if value >= 0:  # Only accept non-negative values
                        return value
                except (ValueError, TypeError):
                    continue
        
        # Try to calculate from current and voltage if available
        if 'current' in record and 'voltage' in record and 'duration' in record:
            try:
                current = float(record.get('current', 0))
                voltage = float(record.get('voltage', 0))
                duration = float(record.get('duration', 0)) / 60  # Convert minutes to hours
                energy = (current * voltage * duration) / 1000  # Convert to kWh
                if energy > 0:
                    return energy
            except (ValueError, TypeError):
                pass
        
        return None
    
    @staticmethod
    def fetch_and_parse(report_name: str = "depot") -> pd.DataFrame:
        """
        Fetch and parse CMS data in one call.
        
        Args:
            report_name: Report name to fetch
            
        Returns:
            DataFrame with parsed CMS data
        """
        try:
            api_response = CMSAPIClient.fetch_depot_data(report_name)
            df = CMSAPIClient.parse_charging_sessions(api_response)
            return df
        except Exception as e:
            # logger.error(f"Error in fetch_and_parse: {e}")
            return pd.DataFrame()
