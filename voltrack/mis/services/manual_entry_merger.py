"""
Manual Entry Merger Service
============================
Merges calculated trip data with manual DailyLog entries.
"""

import logging
import pandas as pd
from typing import List, Dict, Any, Optional
from datetime import date
from decimal import Decimal
from django.db.models import Q
from ..models import DailyLog, CalculatedTrip
from livetracker.vehicle_mapping import TRUCK_TO_TROLLEY_MAPPING, TROLLEY_TO_TRUCK_MAPPING

logger = logging.getLogger(__name__)


class ManualEntryMerger:
    """Merge calculated trips with manual DailyLog entries."""
    
    def merge_trips_with_logs(
        self,
        calculated_trips: List[Dict[str, Any]],
        start_date: date,
        end_date: date
    ) -> List[Dict[str, Any]]:
        """
        Merge calculated trip data with manual entries.
        
        Args:
            calculated_trips: List of calculated trip dictionaries
            start_date: Start date for log lookup
            end_date: End date for log lookup
            
        Returns:
            List of merged trip dictionaries with all fields
        """
        logger.info(f"Merging {len(calculated_trips)} calculated trips with manual logs")
        
        # Fetch all relevant DailyLog entries
        daily_logs = DailyLog.objects.filter(
            log_date__gte=start_date,
            log_date__lte=end_date
        ).select_related('created_by')
        
        # Create lookup dict: (date, vehicle_no) -> DailyLog
        log_lookup = {}
        for log in daily_logs:
            if log.horse_no:
                key = (log.log_date, log.horse_no)
                log_lookup[key] = log
        
        logger.info(f"Found {len(log_lookup)} manual log entries")
        
        merged_trips = []
        
        for calc_trip in calculated_trips:
            vehicle_no = calc_trip.get('vehicle_no')
            trip_date = calc_trip.get('log_date')
            
            if not vehicle_no or not trip_date:
                continue
            
            # Try to find matching manual entry
            manual_log = self._find_matching_log(vehicle_no, trip_date, log_lookup)
            
            # Merge data
            merged = self._merge_single_trip(calc_trip, manual_log, vehicle_no)
            merged_trips.append(merged)
        
        logger.info(f"Merged {len(merged_trips)} trips")
        return merged_trips
    
    def _find_matching_log(
        self,
        vehicle_no: str,
        trip_date: date,
        log_lookup: Dict
    ) -> Optional[DailyLog]:
        """
        Find matching manual log entry for vehicle and date.
        
        Checks:
        1. Direct match on vehicle_no
        2. Check if vehicle_no is a trolley, lookup truck
        3. Check if vehicle_no is a truck, lookup trolley
        
        Args:
            vehicle_no: Vehicle registration number
            trip_date: Trip date
            log_lookup: Dictionary of (date, vehicle_no) -> DailyLog
            
        Returns:
            Matching DailyLog or None
        """
        # Direct match
        key = (trip_date, vehicle_no)
        if key in log_lookup:
            return log_lookup[key]
        
        # Check if vehicle_no is trolley -> lookup truck
        if vehicle_no in TROLLEY_TO_TRUCK_MAPPING:
            truck_no = TROLLEY_TO_TRUCK_MAPPING[vehicle_no]
            key = (trip_date, truck_no)
            if key in log_lookup:
                logger.info(f"Found manual entry for truck {truck_no} (trolley: {vehicle_no})")
                return log_lookup[key]
        
        # Check if vehicle_no is truck -> lookup trolley
        if vehicle_no in TRUCK_TO_TROLLEY_MAPPING:
            trolley_no = TRUCK_TO_TROLLEY_MAPPING[vehicle_no]
            key = (trip_date, trolley_no)
            if key in log_lookup:
                logger.info(f"Found manual entry for trolley {trolley_no} (truck: {vehicle_no})")
                return log_lookup[key]
        
        return None
    
    def _merge_single_trip(
        self,
        calc_trip: Dict[str, Any],
        manual_log: Optional[DailyLog],
        vehicle_no: str
    ) -> Dict[str, Any]:
        """
        Merge single calculated trip with manual log.
        
        Priority:
        - Manual entry values override where present
        - Calculated values fill in gaps
        - If manual entry has different vehicle mapping, use that
        
        Args:
            calc_trip: Calculated trip dictionary
            manual_log: Manual DailyLog entry or None
            vehicle_no: Vehicle number from calculation
            
        Returns:
            Merged dictionary with all fields
        """
        merged = calc_trip.copy()
        
        if manual_log:
            # Manual entry fields (override calculated)
            merged['driver_id'] = manual_log.driver_id or merged.get('driver_id')
            merged['lr'] = manual_log.lr
            merged['from_location'] = manual_log.from_location or "Manawar"
            merged['trailer_no'] = manual_log.trailer_no
            merged['trailer_oem'] = manual_log.trailer_oem
            merged['delivery_no'] = manual_log.delivery_no
            merged['tonnage_load'] = manual_log.tonnage_load
            merged['tonnage_unload'] = manual_log.tonnage_unload
            merged['toll_paid_manawar_jhulwania'] = manual_log.toll_paid_manawar_jhulwania
            merged['toll_paid_jhulwania_dhule'] = manual_log.toll_paid_jhulwania_dhule
            merged['maintenance'] = manual_log.maintenance
            
            # Julwaniya trip info
            merged['driver_id_jhulwania'] = manual_log.driver_id_jhulwania
            merged['trailer_no_jhulwania'] = manual_log.trailer_no_jhulwania
            merged['horse_no_jhulwania'] = manual_log.horse_no_jhulwania
            
            # If manual entry has horse_no and it's different, use that as primary vehicle
            if manual_log.horse_no and manual_log.horse_no != vehicle_no:
                logger.info(f"Manual entry overrides vehicle: {vehicle_no} -> {manual_log.horse_no}")
                merged['vehicle_no'] = manual_log.horse_no
                merged['vehicle_no_calculated'] = vehicle_no
            
            merged['has_manual_entry'] = True
            merged['manual_log_id'] = manual_log.id
        else:
            # No manual entry - use defaults
            merged['driver_id'] = None
            merged['lr'] = None
            merged['from_location'] = "Manawar"
            merged['trailer_no'] = None
            merged['trailer_oem'] = None
            merged['delivery_no'] = None
            merged['tonnage_load'] = None
            merged['tonnage_unload'] = None
            merged['toll_paid_manawar_jhulwania'] = None
            merged['toll_paid_jhulwania_dhule'] = None
            merged['maintenance'] = None
            merged['driver_id_jhulwania'] = None
            merged['trailer_no_jhulwania'] = None
            merged['horse_no_jhulwania'] = None
            merged['has_manual_entry'] = False
            merged['manual_log_id'] = None
        
        # Ensure calculated fields are present
        merged['vehicle_no'] = merged.get('vehicle_no', vehicle_no)
        
        return merged
    
    def save_calculated_trips(self, trips: List[Dict[str, Any]]) -> int:
        """
        Save or update calculated trips in database.
        
        Args:
            trips: List of trip dictionaries
            
        Returns:
            Number of trips saved
        """
        saved_count = 0
        
        for trip_data in trips:
            vehicle_no = trip_data.get('vehicle_no')
            manawar_in_time = trip_data.get('manawar_in_time')
            
            if not vehicle_no or not manawar_in_time:
                continue
            
            try:
                # Update or create
                calc_trip, created = CalculatedTrip.objects.update_or_create(
                    vehicle_no=vehicle_no,
                    manawar_in_time=manawar_in_time,
                    defaults=self._extract_model_fields(trip_data)
                )
                
                # Store raw data
                calc_trip.set_raw_data(trip_data)
                calc_trip.save()
                
                saved_count += 1
                
            except Exception as e:
                logger.error(f"Failed to save trip for {vehicle_no}: {e}")
                continue
        
        logger.info(f"Saved {saved_count} calculated trips to database")
        return saved_count
    
    def _convert_to_decimal(self, value: Any) -> Optional[Decimal]:
        """Convert value to Decimal, handling None, NaN, and string inputs."""
        if value is None:
            return None
        
        # Handle pandas NaN
        if pd.isna(value):
            return None
        
        try:
            # Convert to Decimal
            if isinstance(value, Decimal):
                return value
            elif isinstance(value, str):
                return Decimal(value)
            elif isinstance(value, (int, float)):
                return Decimal(str(value))  # Convert to string first to avoid float precision issues
            else:
                # Handle numpy types (int64, float64, etc)
                return Decimal(str(value))
        except (ValueError, TypeError):
            logger.warning(f"Cannot convert {value} (type: {type(value)}) to Decimal")
            return None
    
    def _extract_model_fields(self, trip_data: Dict[str, Any]) -> Dict[str, Any]:
        """Extract only fields that exist in CalculatedTrip model and convert to proper types."""
        model_fields = {
            'log_date', 'manawar_in_time', 'manawar_out_time', 'start_soc',
            'trip_start_km', 'closing_soc', 'dhar_charging_start_date',
            'dhar_charging_start_time', 'dhar_charging_end_time', 'dhar_kwh',
            'dhar_charging_duration', 'manawar_loading_time',
            'manawar_julwaniya_stoppage', 'manawar_julwaniya_moving',
            'manawar_julwaniya_total', 'julwaniya_entry_time',
            'julwaniya_exit_time', 'closing_km_julwaniya', 'end_soc_julwaniya',
            'start_soc_julwaniya', 'closing_soc_julwaniya',
            'julwaniya_charging_start_date', 'julwaniya_charging_start_time',
            'julwaniya_charging_end_time', 'julwaniya_kwh',
            'julwaniya_charging_duration', 'idle_time_julwaniya',
            'start_km_after_julwaniya', 'julwaniya_dhule_stoppage',
            'dhule_entry_time', 'dhule_exit_time', 'closing_km_dhule',
            'end_soc_dhule', 'start_soc_dhule', 'closing_soc_dhule',
            'dhule_charging_start_date', 'dhule_charging_start_time',
            'dhule_charging_end_time', 'dhule_kwh', 'dhule_charging_duration',
            'idle_time_dhule', 'km_return_julwaniya', 'end_soc_return',
            'start_soc_return', 'closing_soc_return',
            'julwaniya_entry_time_return', 'julwaniya_exit_time_return',
            'julwaniya_return_charging_start_date',
            'julwaniya_return_charging_start_time',
            'julwaniya_return_charging_end_time', 'julwaniya_return_kwh',
            'julwaniya_return_charging_duration', 'dhar_reach_time',
            'trip_closed_km', 'all_station_total_charging_hours',
            'vehicle_total_trip_time', 'total_distance_km', 'total_kwh',
            'efficiency_kwh_per_km', 'total_trip_km'
        }
        
        # Fields that should be Decimal
        decimal_fields = {
            'start_soc', 'trip_start_km', 'closing_soc', 'dhar_kwh',
            'closing_km_julwaniya', 'end_soc_julwaniya', 'start_soc_julwaniya',
            'closing_soc_julwaniya', 'julwaniya_kwh', 'start_km_after_julwaniya',
            'closing_km_dhule', 'end_soc_dhule', 'start_soc_dhule',
            'closing_soc_dhule', 'dhule_kwh', 'km_return_julwaniya',
            'end_soc_return', 'start_soc_return', 'closing_soc_return',
            'julwaniya_return_kwh', 'trip_closed_km', 'total_distance_km',
            'total_kwh', 'efficiency_kwh_per_km', 'total_trip_km'
        }
        
        result = {}
        for k, v in trip_data.items():
            if k not in model_fields:
                continue
            
            # Convert decimal fields
            if k in decimal_fields:
                result[k] = self._convert_to_decimal(v)
            else:
                result[k] = v
        
        return result
