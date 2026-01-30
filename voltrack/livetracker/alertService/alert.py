"""
alert.py: Main orchestration and service class for the alert system.

This module defines the alertService class, which is responsible for:
    - Fetching vehicle data from an external API at regular intervals
    - Transforming and normalizing the API data for downstream processing
    - Invoking the batch alert processor to generate alerts based on vehicle data
    - Sending alerts (currently via logging/print, can be extended to other channels)
    - Managing the monitoring loop in a background thread

Key methods:
    - start_monitoring(): Starts periodic data fetching and alert processing
    - stop_monitoring(): Stops the monitoring loop
    - fetch_vehicle_data(): Retrieves vehicle data from the API
    - transform_api_data(): Normalizes API data for processing
    - process_vehicle_data(): Runs the alert processor and sends alerts

This class acts as the entry point and orchestrator for the alert service, separating orchestration from business logic (which resides in alert_processor and alert_checks).
"""

import requests
import time
import logging
from threading import Thread
from typing import Optional, Dict, Any, List
from datetime import datetime
from livetracker.alertService.alert_processor import process_batch


class alertService:
    def __init__(self, auth_token: str):
        """
        Initialize the alert service
        Args:
            auth_token: Authorization token for API authentication (x-api-key header)
        """
        self.api_url = "https://smartfastapi.transvolt.org/vehicleiplt"
        self.auth_token = auth_token
        self.headers = {"x-api-key": auth_token}
        self.is_running = False
        self.fetch_thread = None

        # Setup logging
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )
        self.logger = logging.getLogger(__name__)

    def send_alert(self, message: str):
        """
        Send an alert message
        Args:
            message: Alert message to send
        """
        # self.logger.warning(f"Alert sent: {message}")
        # print(f"Alert sent: {message}")

    def fetch_vehicle_data(self) -> Optional[List[Dict[str, Any]]]:
        """
        Fetch vehicle data from the API
        Returns: List of vehicle data or None if request fails
        """
        try:
            self.logger.info("Fetching vehicle data from API...")
            response = requests.get(self.api_url, headers=self.headers, timeout=30)
            response.raise_for_status()
            data = response.json()

            if isinstance(data, list):
                self.logger.info(f"Successfully fetched data for {len(data)} vehicles")
                return data
            else:
                self.logger.warning("API response is not a list, wrapping in list")
                return [data]

        except requests.exceptions.Timeout:
            self.logger.error("Request timeout while fetching vehicle data")
            return None
        except requests.exceptions.ConnectionError:
            self.logger.error("Connection error while fetching vehicle data")
            return None
        except requests.exceptions.HTTPError as e:
            self.logger.error(f"HTTP error: {e.response.status_code} - {e}")
            return None
        except requests.exceptions.RequestException as e:
            self.logger.error(f"Error fetching vehicle data: {e}")
            return None
        except ValueError as e:
            self.logger.error(f"Error parsing JSON response: {e}")
            return None

    def transform_api_data(
        self, api_data: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Transform API data format to match processor expectations
        Args:
            api_data: Raw data from API
        Returns: Transformed data ready for processor
        """
        transformed = []
        for record in api_data:
            try:
                # Extract vehicle_id from vehicle_no (remove spaces) or use vehicle_no as ID
                vehicle_no = record.get("vehicle_no", "")
                vehicle_id = vehicle_no.replace(" ", "") if vehicle_no else ""

                # Parse last_connected date - handle both formats
                # Smartfastapi: "2026-01-21T00:11:00+05:30" (ISO format)
                # Old API: "08-10-2025 18:57" (DD-MM-YYYY HH:MM)
                last_connected_str = record.get("last_connected", "")
                last_connected_iso = None
                if last_connected_str:
                    try:
                        # Try ISO format first (smartfastapi)
                        if 'T' in last_connected_str:
                            # Already in ISO format, use as-is
                            last_connected_iso = last_connected_str
                        else:
                            # Parse DD-MM-YYYY HH:MM format (old API)
                            dt = datetime.strptime(last_connected_str, "%d-%m-%Y %H:%M")
                            last_connected_iso = dt.strftime("%Y-%m-%dT%H:%M:%S+05:30")
                    except ValueError:
                        self.logger.warning(
                            f"Could not parse date: {last_connected_str}"
                        )
                        last_connected_iso = datetime.now().strftime(
                            "%Y-%m-%dT%H:%M:%S+05:30"
                        )

                # Map vehicle_status to expected format
                vehicle_status = record.get("vehicle_status", "Unknown")
                if vehicle_status == "Offline":
                    vehicle_status = "Stop"  # Treat offline as stopped

                transformed_record = {
                    "vehicle_id": vehicle_id,
                    "vehicle_no": vehicle_no,
                    "gps_location": record.get("gps_location", ""),
                    "soc": int(record.get("soc", 0)),
                    "vehicle_status": vehicle_status,
                    "last_connected": last_connected_iso,
                    "driver_name": f"DRI{vehicle_id}",  # Generate driver name if not provided
                }
                transformed.append(transformed_record)

            except Exception as e:
                self.logger.error(f"Error transforming record {record}: {e}")
                continue

        return transformed

    def process_vehicle_data(self, data: List[Dict[str, Any]]):
        """
        Process the fetched vehicle data and check for alert conditions
        Args:
            data: Vehicle data received from API
        """
        if not data:
            self.logger.warning("No data to process")
            return

        try:
            # Transform API data to processor format
            transformed_data = self.transform_api_data(data)

            if not transformed_data:
                self.logger.warning("No valid data after transformation")
                return

            # Call the processor to generate alerts
            alerts = process_batch(transformed_data)

            if alerts:
                # Send each alert
                for alert in alerts:
                    self.send_alert(alert)

        except Exception as e:
            self.logger.error(f"Error processing vehicle data: {e}", exc_info=True)

    def _check_vehicle_alerts(self, vehicle: Dict[str, Any]):
        """
        Check individual vehicle for alert conditions
        Args:
            vehicle: Single vehicle data dictionary
        """
        # TODO: Implement your alert conditions here
        # Example conditions:
        # - Low battery
        # - Geofence violations
        # - Speed violations
        # - Maintenance alerts
        pass

    def start_monitoring(self):
        """
        Start monitoring vehicle data every 60 seconds
        """
        if self.is_running:
            self.logger.warning("Monitoring is already running")
            return

        self.is_running = True
        self.fetch_thread = Thread(target=self._monitoring_loop)
        self.fetch_thread.daemon = True
        self.fetch_thread.start()
        self.logger.info("Started vehicle data monitoring (60 second interval)")

    def _monitoring_loop(self):
        """
        Internal loop that fetches data every 60 seconds
        """
        while self.is_running:
            try:
                data = self.fetch_vehicle_data()

                if data:
                    self.process_vehicle_data(data)
                else:
                    self.logger.warning(
                        "Failed to fetch data, will retry in 60 seconds"
                    )

            except Exception as e:
                self.logger.error(f"Unexpected error in monitoring loop: {e}")

            # Wait for 60 seconds before next fetch
            time.sleep(60)

    def stop_monitoring(self):
        """
        Stop the monitoring loop
        """
        if self.is_running:
            self.is_running = False
            if self.fetch_thread:
                self.fetch_thread.join(timeout=5)
            self.logger.info("Stopped vehicle data monitoring")
        else:
            self.logger.warning("Monitoring is not running")
