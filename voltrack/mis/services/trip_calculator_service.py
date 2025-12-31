"""
Trip Calculator Service
=======================
Core logic for calculating trip metrics from geofence visits.
"""

import pandas as pd
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime
from .geofence_processor import GeofenceProcessor, haversine_m
from .geofence_config import BATTERY_CAPACITY_KWH

logger = logging.getLogger(__name__)


def seconds_to_hhmm(sec: float) -> str:
    """Convert seconds to HH:MM format."""
    if pd.isna(sec) or sec is None:
        return "00:00"
    total_minutes = int(round(sec / 60.0))
    hours = total_minutes // 60
    minutes = total_minutes % 60
    return f"{hours:02d}:{minutes:02d}"

class TripCalculator:
    """Calculate trip metrics from telemetry intervals."""
    def __init__(self):
        self.geofence_processor = GeofenceProcessor()

    def calculate_trips(self, telemetry_df: pd.DataFrame) -> List[Dict[str, Any]]:
        import time
        t_start = time.time()
        if telemetry_df.empty:
            logger.warning("No telemetry data provided")
            return []
        logger.info(f"Calculating trips for {telemetry_df['vehicle_no'].nunique()} vehicles, {len(telemetry_df)} records")
        t_geofence = time.time()
        telemetry_df = self.geofence_processor.process_telemetry(telemetry_df)
        logger.info(f"⏱️ Geofence processing: {time.time() - t_geofence:.2f}s")
        t_intervals = time.time()
        intervals_df = self.geofence_processor.build_intervals(telemetry_df)
        logger.info(f"⏱️ Interval building: {time.time() - t_intervals:.2f}s")
        if intervals_df.empty:
            logger.warning("No valid intervals found")
            return []
        t_calc = time.time()
        all_trips = []
        vehicle_list = intervals_df['vehicle_no'].unique()
        logger.info(f"Processing {len(vehicle_list)} vehicles: {', '.join(vehicle_list)}")
        for idx, vehicle_no in enumerate(vehicle_list, 1):
            logger.info(f"  [{idx}/{len(vehicle_list)}] Processing vehicle: {vehicle_no}")
            vehicle_intervals = intervals_df[intervals_df['vehicle_no'] == vehicle_no].reset_index(drop=True)
            logger.debug(f"    {vehicle_no}: {len(vehicle_intervals)} intervals")
            trips = self._calculate_trips_for_vehicle(vehicle_no, vehicle_intervals)
            all_trips.extend(trips)
        logger.info(f"⏱️ Trip calculation: {time.time() - t_calc:.2f}s")
        logger.info(f"✅ Calculated {len(all_trips)} complete trips in {time.time() - t_start:.2f}s total")
        return all_trips

    def _calculate_trips_for_vehicle(self, vehicle_no: str, intervals_df: pd.DataFrame) -> List[Dict[str, Any]]:
        """
        Calculate trips for a single vehicle.
        CRITICAL FIX: Use i += 3 to allow overlapping trips (return Manawar becomes next trip start).
        """
        trips = []
        visits = self.geofence_processor.build_cluster_visits(intervals_df)
        if len(visits) < 4:
            logger.info(f"Vehicle {vehicle_no}: Insufficient visits ({len(visits)}) for complete trip (need 4)")
            if visits:
                visit_sequence = " → ".join([v["cluster"] for v in visits])
                logger.info(f"  Visit sequence: {visit_sequence}")
            return trips
        visit_sequence = " → ".join([v["cluster"] for v in visits])
        logger.debug(f"Vehicle {vehicle_no}: Visit sequence: {visit_sequence}")
        i = 0
        trips_found = 0
        while i < len(visits) - 3:
            v1, v2, v3, v4 = visits[i], visits[i + 1], visits[i + 2], visits[i + 3]
            if (v1["cluster"] == "Manawar" and v2["cluster"] == "Julwaniya" and 
                v3["cluster"] == "Dhule" and v4["cluster"] == "Manawar"):
                # Find return Julwaniya visit as a separate cluster visit (between Dhule and Manawar return)
                julwaniya_return_visit = None
                for k in range(len(visits)):
                    if (visits[k]["cluster"] == "Julwaniya" and 
                        visits[k]["start_idx"] > v3["end_idx"] and 
                        visits[k]["end_idx"] < v4["start_idx"]):
                        julwaniya_return_visit = visits[k]
                        logger.info(f"Vehicle {vehicle_no}: Found return Julwaniya CLUSTER VISIT at position {k}")
                        break
                if julwaniya_return_visit is None:
                    logger.debug(f"Vehicle {vehicle_no}: No return Julwaniya cluster visit found (will search in road3 intervals)")
                trip = self._compute_trip_metrics(vehicle_no, intervals_df, v1, v2, v3, v4, julwaniya_return_visit)
                trips.append(trip)
                trips_found += 1
                # CRITICAL FIX: Move by 3 (not 4) to allow overlapping trips
                i += 3
            else:
                i += 1
        if trips_found > 0:
            logger.info(f"Vehicle {vehicle_no}: Found {trips_found} complete trip(s)")
        else:
            logger.warning(f"Vehicle {vehicle_no}: No complete trips found in {len(visits)} visits")
            logger.warning(f"  Expected pattern: Manawar→Julwaniya→Dhule→Manawar")
            logger.warning(f"  Got: {visit_sequence}")
        return trips

    def _compute_trip_metrics(
        self,
        vehicle_no: str,
        intervals_df: pd.DataFrame,
        M1: Dict,
        J: Dict,
        D: Dict,
        M2: Dict,
        J_return: Optional[Dict] = None
    ) -> Dict[str, Any]:
        row = {}
        row["vehicle_no"] = vehicle_no
        
        # Helper to slice intervals for a visit
        def visit_slice(v):
            return intervals_df.loc[v["start_idx"]:v["end_idx"]].copy()
        
        manawar1_df = visit_slice(M1)
        julwaniya_df = visit_slice(J)
        dhule_df = visit_slice(D)
        manawar2_df = visit_slice(M2)
        
        # ========== MANAWAR BLOCK (M1) ==========
        manawar_in_ts = M1["start_ts"]
        manawar_charging_fence = manawar1_df[
            manawar1_df["geofence"] == "Manawar Charging Point"
        ] if not manawar1_df.empty else pd.DataFrame()
        sub_charge_M = manawar_charging_fence[
            manawar_charging_fence["status"] == "Charging"
        ] if not manawar_charging_fence.empty else pd.DataFrame()
        manawar_loading_fence = manawar1_df[
            manawar1_df["geofence"] == "Manawar Loading Area"
        ] if not manawar1_df.empty else pd.DataFrame()
        exit_timestamps = [M1["end_ts"]]  # Cluster exit
        if not manawar_loading_fence.empty:
            exit_timestamps.append(manawar_loading_fence.iloc[-1]['end_ts'])
        if not manawar_charging_fence.empty:
            exit_timestamps.append(manawar_charging_fence.iloc[-1]['end_ts'])
        if not sub_charge_M.empty:
            exit_timestamps.append(sub_charge_M.iloc[-1]['end_ts'])
        manawar_out_ts = max(exit_timestamps)
        row["log_date"] = manawar_in_ts.date()
        row["manawar_in_time"] = manawar_in_ts
        row["manawar_out_time"] = manawar_out_ts
        row["vehicle_out_time"] = manawar_out_ts  # Ensure vehicle out time matches Manawar out time
        if not manawar1_df.empty:
            row["start_soc"] = manawar1_df.iloc[0].get('soc')
            row["trip_start_km"] = manawar1_df.iloc[0].get('odometer')
        # (Redundant sub_charge_M redefinition removed)
        charge_M_sec = sub_charge_M["duration_s"].sum() if not sub_charge_M.empty else 0
        row["dhar_charging_duration"] = seconds_to_hhmm(charge_M_sec)
        if not sub_charge_M.empty:
            charge_start_M = sub_charge_M.iloc[0]['start_ts']
            charge_end_M = sub_charge_M.iloc[-1]['end_ts']
            row["dhar_charging_start_date"] = charge_start_M.date()
            row["dhar_charging_start_time"] = charge_start_M.time()
            row["dhar_charging_end_time"] = charge_end_M.time()
            start_soc = sub_charge_M.iloc[0].get('soc', 0)
            end_soc = sub_charge_M.iloc[-1].get('soc_next', start_soc)
            if pd.notna(start_soc) and pd.notna(end_soc):
                row["dhar_kwh"] = (end_soc - start_soc) / 100.0 * BATTERY_CAPACITY_KWH
                row["closing_soc"] = end_soc
        if not manawar_loading_fence.empty:
            load_entry_ts = manawar_loading_fence.iloc[0]['start_ts']
            load_exit_ts = manawar_loading_fence.iloc[-1]['end_ts']
            load_sec = (load_exit_ts - load_entry_ts).total_seconds()
            row["manawar_loading_time"] = seconds_to_hhmm(load_sec)
        
        # ========== ROAD: MANAWAR -> JULWANIYA ==========
        road1 = pd.DataFrame()
        if M1["end_idx"] + 1 <= J["start_idx"] - 1:
            road1 = intervals_df.loc[M1["end_idx"] + 1:J["start_idx"] - 1].copy()
        
        julwaniya_in_ts = J["start_ts"]
        total_road1_sec = (julwaniya_in_ts - manawar_out_ts).total_seconds()
        
        if not road1.empty:
            is_road = ~road1["cluster"].isin(["Manawar", "Julwaniya", "Dhule"])
            road1_road = road1[is_road]
            road1_stoppage_sec = road1_road[road1_road["status"] == "Stop"]["duration_s"].sum()
            road1_moving_sec = road1_road[road1_road["status"] == "Moving"]["duration_s"].sum()
        else:
            road1_stoppage_sec = 0
            road1_moving_sec = 0
        
        row["manawar_julwaniya_stoppage"] = seconds_to_hhmm(road1_stoppage_sec)
        row["manawar_julwaniya_moving"] = seconds_to_hhmm(road1_moving_sec)
        row["manawar_julwaniya_total"] = seconds_to_hhmm(total_road1_sec)
        
        # ========== JULWANIYA BLOCK (J) - FORWARD JOURNEY ==========
        julwaniya_in_ts_actual = julwaniya_df.iloc[0]['start_ts'] if not julwaniya_df.empty else J["start_ts"]
        julwaniya_charging_fence = julwaniya_df[
            julwaniya_df["geofence"] == "Jhulwania Charging Point"
        ] if not julwaniya_df.empty else pd.DataFrame()
        sub_charge_J = julwaniya_df[
            (julwaniya_df["geofence"] == "Jhulwania Charging Point") &
            (julwaniya_df["status"] == "Charging")
        ] if not julwaniya_df.empty else pd.DataFrame()
        exit_timestamps = [julwaniya_df.iloc[-1]['end_ts']] if not julwaniya_df.empty else [J["end_ts"]]
        if not julwaniya_charging_fence.empty:
            exit_timestamps.append(julwaniya_charging_fence.iloc[-1]['end_ts'])
        if not sub_charge_J.empty:
            exit_timestamps.append(sub_charge_J.iloc[-1]['end_ts'])
        julwaniya_out_ts_actual = max(exit_timestamps)
        
        row["julwaniya_entry_time"] = julwaniya_in_ts_actual
        row["julwaniya_exit_time"] = julwaniya_out_ts_actual
        
        if not julwaniya_df.empty:
            row["closing_km_julwaniya"] = julwaniya_df.iloc[0].get('odometer')
            row["start_soc_julwaniya"] = julwaniya_df.iloc[0].get('soc')
        
        charge_J_sec = sub_charge_J["duration_s"].sum() if not sub_charge_J.empty else 0
        row["julwaniya_charging_duration"] = seconds_to_hhmm(charge_J_sec)
        
        if not sub_charge_J.empty:
            charge_start_ts = sub_charge_J.iloc[0]['start_ts']
            charge_end_ts = sub_charge_J.iloc[-1]['end_ts']
            row["julwaniya_charging_start_date"] = charge_start_ts.date()
            row["julwaniya_charging_start_time"] = charge_start_ts.time()
            row["julwaniya_charging_end_time"] = charge_end_ts.time()
            
            start_soc = sub_charge_J.iloc[0].get('soc', 0)
            end_soc = sub_charge_J.iloc[-1].get('soc_next', start_soc)
            if pd.notna(start_soc) and pd.notna(end_soc):
                row["julwaniya_kwh"] = (end_soc - start_soc) / 100.0 * BATTERY_CAPACITY_KWH
                row["closing_soc_julwaniya"] = end_soc
        
        # Idle time based on actual visit duration
        julwaniya_tat_sec = (julwaniya_out_ts_actual - julwaniya_in_ts_actual).total_seconds()
        idle_J_sec = max(julwaniya_tat_sec - charge_J_sec, 0)
        row["idle_time_julwaniya"] = seconds_to_hhmm(idle_J_sec)
        
        # ========== ROAD: JULWANIYA -> DHULE ==========
        road2 = pd.DataFrame()
        if J["end_idx"] + 1 <= D["start_idx"] - 1:
            road2 = intervals_df.loc[J["end_idx"] + 1:D["start_idx"] - 1].copy()
        
        dhule_in_ts = D["start_ts"]
        total_road2_sec = (dhule_in_ts - julwaniya_out_ts_actual).total_seconds()
        
        if not road2.empty:
            is_road2 = ~road2["cluster"].isin(["Manawar", "Julwaniya", "Dhule"])
            road2_road = road2[is_road2]
            road2_stoppage_sec = road2_road[road2_road["status"] == "Stop"]["duration_s"].sum()
        else:
            road2_stoppage_sec = 0
        
        row["julwaniya_dhule_stoppage"] = seconds_to_hhmm(road2_stoppage_sec)
        
        # Get start KM after exiting Julwaniya
        if not road2.empty:
            row["start_km_after_julwaniya"] = road2.iloc[0].get('odometer')
        
        # ========== DHULE BLOCK (D) ==========
        dhule_unloading_fence = dhule_df[
            dhule_df["geofence"] == "Dhule Unloading Point"
        ] if not dhule_df.empty else pd.DataFrame()
        dhule_charging_fence = dhule_df[
            (dhule_df["geofence"] == "Dhule Charging Point 1") |
            (dhule_df["geofence"] == "Dhule Charging Point 2") |
            (dhule_df["geofence"] == "Dhule Charging Point 3")
        ] if not dhule_df.empty else pd.DataFrame()
        sub_charge_D = dhule_df[
            (dhule_df["geofence"] == "Charging Fence Dhule") &
            (dhule_df["status"] == "Charging")
        ] if not dhule_df.empty else pd.DataFrame()
        exit_timestamps = [D["end_ts"]]  # Cluster exit
        if not dhule_unloading_fence.empty:
            exit_timestamps.append(dhule_unloading_fence.iloc[-1]['end_ts'])
        if not dhule_charging_fence.empty:
            exit_timestamps.append(dhule_charging_fence.iloc[-1]['end_ts'])
        if not sub_charge_D.empty:
            exit_timestamps.append(sub_charge_D.iloc[-1]['end_ts'])
        dhule_out_ts = max(exit_timestamps)
        
        row["dhule_entry_time"] = dhule_in_ts
        row["dhule_exit_time"] = dhule_out_ts
        
        if not dhule_df.empty:
            row["closing_km_dhule"] = dhule_df.iloc[0].get('odometer')
            row["start_soc_dhule"] = dhule_df.iloc[0].get('soc')
        
        charge_D_sec = sub_charge_D["duration_s"].sum() if not sub_charge_D.empty else 0
        row["dhule_charging_duration"] = seconds_to_hhmm(charge_D_sec)
        
        if not sub_charge_D.empty:
            charge_start_D = sub_charge_D.iloc[0]['start_ts']
            charge_end_D = sub_charge_D.iloc[-1]['end_ts']
            row["dhule_charging_start_date"] = charge_start_D.date()
            row["dhule_charging_start_time"] = charge_start_D.time()
            row["dhule_charging_end_time"] = charge_end_D.time()
            
            start_soc = sub_charge_D.iloc[0].get('soc', 0)
            end_soc = sub_charge_D.iloc[-1].get('soc_next', start_soc)
            if pd.notna(start_soc) and pd.notna(end_soc):
                row["dhule_kwh"] = (end_soc - start_soc) / 100.0 * BATTERY_CAPACITY_KWH
                row["closing_soc_dhule"] = end_soc
        
        # Idle time
        dhule_tat_sec = (dhule_out_ts - dhule_in_ts).total_seconds()
        idle_D_sec = max(dhule_tat_sec - charge_D_sec, 0)
        row["idle_time_dhule"] = seconds_to_hhmm(idle_D_sec)
        
        # ========== ROAD: DHULE -> MANAWAR (RETURN) ==========
        road3 = pd.DataFrame()
        if D["end_idx"] + 1 <= M2["start_idx"] - 1:
            road3 = intervals_df.loc[D["end_idx"] + 1:M2["start_idx"] - 1].copy()
        
        back_mnwr_ts = M2["start_ts"]
        
        # ========== RETURN JULWANIYA (OPTIONAL, ALWAYS SEARCH IN ROAD3) ==========
        charge_J_ret_sec = 0
        if not road3.empty:
            # Method 1: Try finding by cluster assignment
            julwaniya_return_df = road3[road3["cluster"] == "Julwaniya"].copy()
            # Method 2: If cluster didn't work, try geofence  
            if julwaniya_return_df.empty:
                logger.debug(f"Vehicle {vehicle_no}: No cluster match in road3, trying geofence")
                julwaniya_return_df = road3[
                    road3["geofence"] == "Jhulwania Charging Point"
                ].copy()
            if not julwaniya_return_df.empty:
                logger.debug(f"Vehicle {vehicle_no}: Found {len(julwaniya_return_df)} return Julwaniya intervals")
                # Entry time = first timestamp
                j_ret_entry = julwaniya_return_df.iloc[0]['start_ts']
                # Get Julwaniya charging point intervals for return journey
                julwaniya_return_charging_fence = julwaniya_return_df[
                    julwaniya_return_df["geofence"] == "Jhulwania Charging Point"
                ]
                # Determine actual Julwaniya return out time
                exit_timestamps = [julwaniya_return_df.iloc[-1]['end_ts']]
                if not julwaniya_return_charging_fence.empty:
                    exit_timestamps.append(julwaniya_return_charging_fence.iloc[-1]['end_ts'])
                j_ret_exit = max(exit_timestamps)
                row["julwaniya_entry_time_return"] = j_ret_entry
                row["julwaniya_exit_time_return"] = j_ret_exit
                # Odometer at return Julwaniya
                row["closing_km_return_julwaniya"] = julwaniya_return_df.iloc[0].get('odometer')
                # Charging during return
                sub_charge_J_ret = julwaniya_return_df[
                    julwaniya_return_df["status"] == "Charging"
                ]
                if not sub_charge_J_ret.empty:
                    charge_start_ret = sub_charge_J_ret.iloc[0]['start_ts']
                    charge_end_ret = sub_charge_J_ret.iloc[-1]['end_ts']
                    row["julwaniya_return_charging_start_date"] = charge_start_ret.date()
                    row["julwaniya_return_charging_start_time"] = charge_start_ret.time()
                    row["julwaniya_return_charging_end_time"] = charge_end_ret.time()
                    charge_J_ret_sec = sub_charge_J_ret["duration_s"].sum()
                    row["julwaniya_return_charging_duration"] = seconds_to_hhmm(charge_J_ret_sec)
                    start_soc = sub_charge_J_ret.iloc[0].get('soc', 0)
                    end_soc = sub_charge_J_ret.iloc[-1].get('soc_next', start_soc)
                    if pd.notna(start_soc) and pd.notna(end_soc):
                        row["julwaniya_return_kwh"] = (end_soc - start_soc) / 100.0 * BATTERY_CAPACITY_KWH
            else:
                # No Julwaniya return visit found - this is NORMAL and OKAY
                logger.debug(f"Vehicle {vehicle_no}: No Julwaniya return visit (vehicle went direct Dhule→Manawar)")
        
        row["dhar_reach_time"] = back_mnwr_ts
        
        if not manawar2_df.empty:
            row["trip_closed_km"] = manawar2_df.iloc[0].get('odometer')
        
        # ========== TOTAL CALCULATIONS ==========
        total_trip_sec = (back_mnwr_ts - manawar_in_ts).total_seconds()
        row["vehicle_total_trip_time"] = seconds_to_hhmm(total_trip_sec)
        
        # Total charging hours
        total_charging_sec = charge_M_sec + charge_J_sec + charge_D_sec + charge_J_ret_sec
        row["all_station_total_charging_hours"] = seconds_to_hhmm(total_charging_sec)
        
        # Calculate distance and energy
        trip_intervals = pd.concat([manawar1_df, road1, julwaniya_df, road2, dhule_df, road3, manawar2_df], ignore_index=True)
        
        if not trip_intervals.empty:
            # Distance
            trip_intervals['distance_m'] = trip_intervals.apply(
                lambda r: haversine_m(r['lat'], r['lon'], r['lat_next'], r['lon_next'])
                if pd.notna(r.get('lat_next')) and pd.notna(r.get('lon_next')) else 0.0,
                axis=1
            )
            total_distance_km = trip_intervals['distance_m'].sum() / 1000.0
            row["total_distance_km"] = round(total_distance_km, 3)
            
            # Energy
            def calc_energy(r):
                if pd.notna(r.get('soc')) and pd.notna(r.get('soc_next')):
                    delta = (r['soc'] - r['soc_next']) / 100.0 * BATTERY_CAPACITY_KWH
                    return max(0.0, delta)
                return 0.0
            
            trip_intervals['energy_kwh'] = trip_intervals.apply(calc_energy, axis=1)
            total_energy_kwh = trip_intervals['energy_kwh'].sum()
            row["total_kwh"] = round(total_energy_kwh, 3)
            
            # Efficiency
            if total_distance_km > 0:
                row["efficiency_kwh_per_km"] = round(total_energy_kwh / total_distance_km, 3)
        
        # Total KM = Odometer difference between trip start and end
        if row.get("trip_start_km") and row.get("trip_closed_km"):
            row["total_trip_km"] = round(row["trip_closed_km"] - row["trip_start_km"], 3)
        
        return row
