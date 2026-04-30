"""
Energy Consumption Comparison Service
======================================
Compares energy consumption data between CMS (Charger Management System)
and BMS (Battery Management System) data sources.

This service fetches:
- CMS data from API endpoint (charging sessions)
- BMS data from AWS Athena (SOC/voltage/current)
- Vehicle master data (battery capacity)

Then calculates and compares energy metrics from both sources to identify discrepancies.
"""

import logging
from datetime import date, datetime, timedelta
from typing import Optional, Dict, List, Any
from pathlib import Path
import re
import pandas as pd
import numpy as np

from .cms_api_client import CMSAPIClient
from .athena_bms_service import AthenaBMSService

# logger = logging.getLogger(__name__)

# SOC discharge calculation constants (from soc_analytics reference)
EPSILON_SOC_STEP = 0.5  # Minimum SOC drop to consider as discharge (0.5%)
MAX_REALISTIC_DISCHARGE_STEP = 2  # Maximum realistic discharge in one step (2%), filter larger as errors


class EnergyComparisonService:
    """Service for comparing CMS and BMS energy consumption data."""
    
    BATTERY_CAPACITY_KWH = 280.0  # Default battery capacity
    # Path resolves to: <workspace>/voltrack/data/vehicle_master_mbmt.csv
    VEHICLE_MASTER_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "vehicle_master_mbmt.csv"
    
    @staticmethod
    def _compute_soc_discharge_from_series(soc_series: pd.Series, epsilon: float = EPSILON_SOC_STEP) -> float:
        """
        Compute total SOC discharge from all points in a series.
        
        Sums up all downward changes in SOC that are:
        - Greater than epsilon (minimum threshold to filter noise)
        - Less than MAX_REALISTIC_DISCHARGE_STEP (filter sensor errors/reboots)
        
        Args:
            soc_series: Pandas Series of SOC values (should be sorted by time, oldest to newest)
            epsilon: Minimum SOC drop to consider as discharge
            
        Returns:
            Total SOC discharge as float, or NaN if insufficient data
        """
        # Drop NaN values and convert to float
        s = soc_series.dropna().astype(float).reset_index(drop=True)
        
        # Need at least 2 points to calculate discharge
        if len(s) <= 1:
            return np.nan
        
        # Calculate differences between consecutive SOC values (previous - current)
        drops = [s.iloc[i] - s.iloc[i + 1] for i in range(len(s) - 1)]
        
        # Sum only valid discharge events:
        # - positive (SOC went down)
        # - greater than epsilon (not just noise)
        # - less than MAX_REALISTIC_DISCHARGE_STEP (not sensor errors)
        total_discharge = sum(
            d for d in drops 
            if epsilon < d <= MAX_REALISTIC_DISCHARGE_STEP
        )
        
        return float(total_discharge)
    
    
    
    @staticmethod
    def _sum_all_soc_decreases(soc_series: pd.Series) -> float:
        """
        Sum all SOC decreases throughout the day.
        
        Tracks every discharge event by looking at consecutive SOC values
        and summing all positive changes (discharge). Filters out only sensor errors
        (drops > 2%) but includes all legitimate discharge events > 0.1%.
        
        Args:
            soc_series: Pandas Series of SOC values sorted by time
            
        Returns:
            Total SOC decrease as float
        """
        s = soc_series.dropna().astype(float).reset_index(drop=True)
        
        if len(s) <= 1:
            return 0.0
        
        # Calculate all drops between consecutive points
        drops = [s.iloc[i] - s.iloc[i + 1] for i in range(len(s) - 1)]
        
        # Sum all discharge events (positive changes) 
        # Filter only unrealistic sensor errors (> 2%)
        total_discharge = sum(
            d for d in drops 
            if 0 < d <= MAX_REALISTIC_DISCHARGE_STEP
        )
        
        return float(total_discharge)
    
    @staticmethod
    def fetch_comparison_data(
        start_date: date,
        end_date: date,
        vehicle_no: Optional[str] = None,
        vehicle_master_df: Optional[pd.DataFrame] = None
    ) -> Dict[str, Any]:
        """
        Fetch and compare energy consumption from CMS and BMS.
        
        Args:
            start_date: Start date for data retrieval
            end_date: End date for data retrieval
            vehicle_no: Optional specific vehicle registration number
            vehicle_master_df: Optional DataFrame with vehicle master data (battery_capacity)
            
        Returns:
            Dict with CMS and BMS comparison data:
            {
                'cms_data': DataFrame with CMS metrics,
                'bms_data': DataFrame with BMS metrics,
                'comparison': DataFrame with side-by-side comparison,
                'summary': Dict with aggregate metrics,
                'discrepancies': List of flagged discrepancies,
                'errors': List of any errors encountered
            }
        """
        try:
            # logger.info(f"Fetching comparison data: {start_date} to {end_date}, vehicle: {vehicle_no or 'all'}")
            
            errors = []
            
            # Fetch CMS data
            try:
                cms_data = EnergyComparisonService._fetch_cms_data()
            except Exception as e:
                # logger.error(f"Error fetching CMS data: {e}")
                cms_data = pd.DataFrame()
                errors.append(f"CMS fetch error: {str(e)}")
            
            # Fetch BMS data from Athena
            try:
                start_str = start_date.strftime("%Y-%m-%d") if isinstance(start_date, date) else str(start_date)
                end_str = end_date.strftime("%Y-%m-%d") if isinstance(end_date, date) else str(end_date)
                bms_data = EnergyComparisonService._fetch_bms_data(start_str, end_str, vehicle_no)
            except Exception as e:
                # logger.error(f"Error fetching BMS data: {e}")
                bms_data = pd.DataFrame()
                errors.append(f"BMS fetch error: {str(e)}")
            
            # Check if we have any data
            if cms_data.empty and bms_data.empty:
                # logger.warning(f"No data available for comparison period")
                return {
                    'cms_data': pd.DataFrame(),
                    'bms_data': pd.DataFrame(),
                    'comparison': pd.DataFrame(),
                    'summary': {},
                    'discrepancies': [],
                    'errors': errors
                }
            
            # Calculate metrics
            if not cms_data.empty:
                cms_metrics = EnergyComparisonService._calculate_cms_metrics(cms_data)
            else:
                cms_metrics = pd.DataFrame()
            
            if not bms_data.empty:
                # Auto-load vehicle master CSV if not provided
                if vehicle_master_df is None:
                    vehicle_master_df = EnergyComparisonService._load_vehicle_master()
                # logger.info(
                #     "BMS metrics capacity source: %s",
                #     "vehicle_master_csv" if vehicle_master_df is not None else f"default({EnergyComparisonService.BATTERY_CAPACITY_KWH} kWh)"
                # )
                bms_metrics = EnergyComparisonService._calculate_bms_metrics(bms_data, vehicle_master_df)
            else:
                bms_metrics = pd.DataFrame()
            
            # Compare the two sources
            comparison = EnergyComparisonService._compare_sources(cms_metrics, bms_metrics)
            
            # Generate summary statistics
            summary = EnergyComparisonService._generate_summary(cms_metrics, bms_metrics, comparison)
            
            # Identify discrepancies
            discrepancies = EnergyComparisonService._identify_discrepancies(comparison, summary)
            
            return {
                'cms_data': cms_metrics,
                'bms_data': bms_metrics,
                'comparison': comparison,
                'summary': summary,
                'discrepancies': discrepancies,
                'errors': errors
            }
            
        except Exception as e:
            # logger.error(f"Error in fetch_comparison_data: {e}")
            return {
                'cms_data': pd.DataFrame(),
                'bms_data': pd.DataFrame(),
                'comparison': pd.DataFrame(),
                'summary': {},
                'discrepancies': [],
                'errors': [str(e)]
            }
    
    @staticmethod
    def _fetch_cms_data() -> pd.DataFrame:
        """Fetch and parse CMS charging data."""
        try:
            # logger.info("Fetching CMS data from API")
            cms_df = CMSAPIClient.fetch_and_parse()
            
            if cms_df.empty:
                # logger.warning("No CMS data returned")
                return pd.DataFrame()
            
            # Filter to only records with registration_number and energy data
            cms_df = cms_df[cms_df['registration_number'].notna()].copy()
            cms_df = cms_df[cms_df['energy_kwh'].notna()].copy()
            
            # logger.info(f"Fetched {len(cms_df)} CMS records")
            return cms_df
            
        except Exception as e:
            # logger.error(f"Error in _fetch_cms_data: {e}")
            raise
    
    @staticmethod
    def _fetch_bms_data(start_date: str, end_date: str, vehicle_no: Optional[str] = None) -> pd.DataFrame:
        """Fetch BMS data from Athena."""
        try:
            # logger.info(f"Fetching BMS data from Athena: {start_date} to {end_date}")
            athena_service = AthenaBMSService()
            bms_df = athena_service.fetch_bms_data_by_date_range(start_date, end_date, vehicle_no)
            
            if bms_df.empty:
                # logger.warning("No BMS data returned from Athena")
                return pd.DataFrame()
            
            # logger.info(f"Fetched {len(bms_df)} BMS records")
            return bms_df
            
        except Exception as e:
            # logger.error(f"Error in _fetch_bms_data: {e}")
            raise
    
    @staticmethod
    def _calculate_cms_metrics(df: pd.DataFrame) -> pd.DataFrame:
        """
        Calculate energy metrics from CMS charging sessions.
        
        CMS data typically has direct energy consumption values from charger.
        """
        if df.empty:
            return pd.DataFrame()
        
        try:
            result = []
            
            # Group by vehicle and date if multiple records exist
            for vehicle_no, vehicle_data in df.groupby('registration_number'):
                total_energy = 0
                total_soc_gain = 0
                session_count = 0
                
                # Sum energy and SOC gain from all sessions
                if 'energy_kwh' in vehicle_data.columns:
                    total_energy = vehicle_data['energy_kwh'].sum()
                    session_count = len(vehicle_data[vehicle_data['energy_kwh'].notna()])
                
                if 'soc_gain' in vehicle_data.columns:
                    total_soc_gain = vehicle_data['soc_gain'].sum()
                
                # Calculate SOC per kWh (average efficiency across all sessions)
                soc_per_kwh = None
                if total_energy > 0 and total_soc_gain > 0:
                    soc_per_kwh = total_soc_gain / total_energy
                
                # Get time range if available
                time_start = vehicle_data['charging_start'].min() if 'charging_start' in vehicle_data.columns else None
                time_end = vehicle_data['charging_end'].max() if 'charging_end' in vehicle_data.columns else None
                
                result.append({
                    'vehicle_no': vehicle_no,
                    'total_energy_kwh': total_energy,
                    'total_soc_gain': total_soc_gain,
                    'soc_per_kwh': soc_per_kwh,
                    'session_count': session_count,
                    'time_start': time_start,
                    'time_end': time_end,
                    'source': 'CMS'
                })
            
            return pd.DataFrame(result)
            
        except Exception as e:
            # logger.error(f"Error calculating CMS metrics: {e}")
            return pd.DataFrame()
    
    @staticmethod
    def _calculate_bms_metrics(df: pd.DataFrame, vehicle_master_df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
        """
        Calculate energy metrics from BMS SOC changes throughout the day.
        
        Uses ALL SOC points (not just start/end) to calculate discharge by:
        1. Tracking all valid SOC values throughout the day
        2. Summing individual discharge events (filtered for noise)
        3. Calculating energy from total discharge and battery capacity
        
        Formula: Energy (kWh) = SOC_discharge (%) * Battery_Capacity (kWh) / 100
        
        Args:
            df: BMS data with registration_number, soc, voltage, current columns
            vehicle_master_df: Optional DataFrame with battery_capacity for each vehicle
        """
        if df.empty:
            return pd.DataFrame()
        
        try:
            result = []
            
            for vehicle_no, vehicle_data in df.groupby('registration_number'):
                vehicle_data = vehicle_data.sort_values('gps_time')
                
                if 'soc' not in vehicle_data.columns:
                    # logger.warning(f"No SOC data for vehicle {vehicle_no}")
                    continue
                
                # Convert SOC to numeric (handles string values, None, NaN)
                soc_series = pd.to_numeric(vehicle_data['soc'], errors='coerce')
                valid_soc_data = soc_series[soc_series.notna()]
                
                if valid_soc_data.empty or len(valid_soc_data) < 2:
                    # logger.warning(f"Insufficient SOC data for vehicle {vehicle_no} (only {len(valid_soc_data)} points)")
                    continue
                
                # Get battery capacity
                if vehicle_master_df is not None and not vehicle_master_df.empty:
                    battery_cap = EnergyComparisonService._get_battery_capacity(vehicle_no, vehicle_master_df)
                else:
                    battery_cap = EnergyComparisonService.BATTERY_CAPACITY_KWH
                
                # Get start and end SOC values (first and last valid SOC throughout the day)
                soc_start = valid_soc_data.iloc[0]
                soc_end = valid_soc_data.iloc[-1]
                
                # Calculate SOC discharge by summing all decreases throughout the day
                # This tracks every discharge event, not just net change
                soc_discharge = EnergyComparisonService._sum_all_soc_decreases(valid_soc_data)
                
                # Count individual discharge events (for diagnostics)
                s = valid_soc_data.reset_index(drop=True)
                drops = [float(s.iloc[i] - s.iloc[i + 1]) for i in range(len(s) - 1)]
                discharge_events_count = sum(1 for d in drops if d > 0)
                
                # Calculate energy from SOC discharge
                energy_kwh = (soc_discharge / 100.0) * battery_cap
                
                # Calculate SOC per kWh (energy efficiency metric)
                soc_per_kwh = soc_discharge / energy_kwh if energy_kwh > 0 else np.nan
                
                # Calculate average temperature during period
                avg_temp = vehicle_data['battery_temp'].mean() if 'battery_temp' in vehicle_data.columns else np.nan
                
                # Try parsing average voltage and current
                try:
                    if 'voltage' in vehicle_data.columns:
                        avg_voltage = pd.to_numeric(vehicle_data['voltage'], errors='coerce').mean()
                    else:
                        avg_voltage = np.nan
                    
                    if 'current' in vehicle_data.columns:
                        avg_current = pd.to_numeric(vehicle_data['current'], errors='coerce').mean()
                    else:
                        avg_current = np.nan
                except Exception:
                    avg_voltage = np.nan
                    avg_current = np.nan
                
                result.append({
                    'vehicle_no': vehicle_no,
                    'total_energy_kwh': round(energy_kwh, 2),
                    'soc_start': round(soc_start, 2),
                    'soc_end': round(soc_end, 2),
                    'soc_discharge': round(soc_discharge, 2),  # Total discharge from all points
                    'discharge_events_count': discharge_events_count,
                    'soc_per_kwh': round(soc_per_kwh, 4) if not pd.isna(soc_per_kwh) else np.nan,
                    'battery_capacity_kwh': battery_cap,
                    'avg_temperature': round(avg_temp, 1) if not pd.isna(avg_temp) else np.nan,
                    'avg_voltage': round(avg_voltage, 2) if not pd.isna(avg_voltage) else np.nan,
                    'avg_current': round(avg_current, 2) if not pd.isna(avg_current) else np.nan,
                    'records_count': len(vehicle_data),
                    'valid_soc_points': len(valid_soc_data),
                    'time_start': vehicle_data['gps_time'].min(),
                    'time_end': vehicle_data['gps_time'].max(),
                    'source': 'BMS'
                })
            
            return pd.DataFrame(result)
            
        except Exception as e:
            # logger.error(f"Error calculating BMS metrics: {e}")
            return pd.DataFrame()
    
    @staticmethod
    def _get_battery_capacity(registration_number: str, vehicle_master_df: pd.DataFrame) -> float:
        """
        Get battery capacity for a vehicle from master data.
        
        Args:
            registration_number: Vehicle registration number
            vehicle_master_df: DataFrame with vehicle master data
            
        Returns:
            Battery capacity in kWh, or default if not found
        """
        try:
            # Try to find matching vehicle
            # Normalize plate for matching: uppercase, remove spaces
            norm = registration_number.replace(" ", "").upper()
            reg_series = vehicle_master_df['registration_number'].astype(str).str.replace(" ", "").str.upper()
            matching = vehicle_master_df[reg_series == norm]
            
            if not matching.empty:
                # Get battery_capacity column
                if 'battery_capacity' in matching.columns:
                    capacity_str = matching['battery_capacity'].iloc[0]
                    # Robust parse: extract first number like 200 or 300 from strings like "200 kWh"
                    try:
                        if isinstance(capacity_str, (int, float)):
                            capacity = float(capacity_str)
                        else:
                            m = re.search(r"(\d+\.?\d*)", str(capacity_str))
                            capacity = float(m.group(1)) if m else EnergyComparisonService.BATTERY_CAPACITY_KWH
                        # logger.info(f"Vehicle master capacity applied for {registration_number}: {capacity} kWh")
                        return capacity
                    except Exception:
                        pass
        except Exception as e:
            # logger.warning(f"Error getting battery capacity for {registration_number}: {e}")
            raise
        
        # logger.info(f"Using default battery capacity for {registration_number}: {EnergyComparisonService.BATTERY_CAPACITY_KWH} kWh")
        return EnergyComparisonService.BATTERY_CAPACITY_KWH

    @staticmethod
    def _load_vehicle_master(csv_path: Optional[Path] = None) -> Optional[pd.DataFrame]:
        """Load vehicle master CSV and return DataFrame filtered to MBMT, if available."""
        try:
            path = csv_path or EnergyComparisonService.VEHICLE_MASTER_DEFAULT_PATH
            if not Path(path).exists():
                # logger.warning(f"Vehicle master CSV not found at {path}; using default capacity {EnergyComparisonService.BATTERY_CAPACITY_KWH} kWh")
                return None
            df = pd.read_csv(path)
            # logger.info(f"Loaded vehicle master CSV: {path} ({len(df)} rows)")
            if 'depot' in df.columns:
                df = df[df['depot'].astype(str).str.contains('MBMT', case=False, na=False)].copy()
                # logger.info(f"Filtered vehicle master to MBMT depot: {len(df)} rows")
            # Ensure necessary columns
            for col in ('registration_number', 'battery_capacity'):
                if col not in df.columns:
                    # logger.warning(f"Vehicle master CSV missing column '{col}'; capacities may not be applied.")
                    return df
            return df
        except Exception as e:
            # logger.warning(f"Failed to load vehicle master CSV: {e}")
            return None
    
    @staticmethod
    def _compare_sources(cms_data: pd.DataFrame, bms_data: pd.DataFrame) -> pd.DataFrame:
        """
        Compare CMS and BMS energy data side-by-side.
        """
        if cms_data.empty and bms_data.empty:
            return pd.DataFrame()
        
        try:
            # Merge on vehicle_no (registration_number in some sources)
            cms_data_copy = cms_data.copy() if not cms_data.empty else pd.DataFrame()
            bms_data_copy = bms_data.copy() if not bms_data.empty else pd.DataFrame()
            
            # Standardize column names
            if 'vehicle_no' in cms_data_copy.columns and 'registration_number' not in cms_data_copy.columns:
                cms_data_copy = cms_data_copy.rename(columns={'vehicle_no': 'registration_number'})
            if 'vehicle_no' in bms_data_copy.columns and 'registration_number' not in bms_data_copy.columns:
                bms_data_copy = bms_data_copy.rename(columns={'vehicle_no': 'registration_number'})
            
            # Prepare CMS data (include SOC per kWh and total SOC gain)
            cms_cols = ['registration_number', 'total_energy_kwh', 'session_count']
            if 'soc_per_kwh' in cms_data_copy.columns:
                cms_cols.append('soc_per_kwh')
            if 'total_soc_gain' in cms_data_copy.columns:
                cms_cols.append('total_soc_gain')
            cms_for_merge = cms_data_copy[cms_cols].rename(
                columns={
                    'total_energy_kwh': 'cms_energy_kwh',
                    'session_count': 'cms_sessions',
                    'soc_per_kwh': 'cms_soc_per_kwh'
                }
            ) if not cms_data_copy.empty else pd.DataFrame()
            
            # Prepare BMS data (include SOC per kWh)
            bms_cols = ['registration_number', 'total_energy_kwh', 'soc_discharge', 'battery_capacity_kwh', 'avg_temperature']
            if 'soc_per_kwh' in bms_data_copy.columns:
                bms_cols.append('soc_per_kwh')
            bms_for_merge = bms_data_copy[bms_cols].rename(
                columns={
                    'total_energy_kwh': 'bms_energy_kwh',
                    'soc_per_kwh': 'bms_soc_per_kwh'
                }
            ) if not bms_data_copy.empty else pd.DataFrame()
            
            if cms_for_merge.empty and bms_for_merge.empty:
                return pd.DataFrame()
            
            # Merge
            if not cms_for_merge.empty and not bms_for_merge.empty:
                comparison = pd.merge(
                    cms_for_merge,
                    bms_for_merge,
                    on='registration_number',
                    how='outer'
                )
            elif not cms_for_merge.empty:
                comparison = cms_for_merge.copy()
                comparison['bms_energy_kwh'] = np.nan
                comparison['soc_discharge'] = np.nan
                comparison['battery_capacity_kwh'] = np.nan
                comparison['avg_temperature'] = np.nan
            else:
                comparison = bms_for_merge.copy()
                comparison['cms_energy_kwh'] = np.nan
                comparison['cms_sessions'] = np.nan
            
            # Calculate difference and percentage
            comparison['energy_diff_kwh'] = (
                comparison.get('cms_energy_kwh', np.nan) - comparison.get('bms_energy_kwh', np.nan)
            )
            
            # Only calculate percent where bms_energy is non-zero
            comparison['energy_diff_percent'] = np.nan
            mask = (comparison['bms_energy_kwh'] != 0) & (comparison['bms_energy_kwh'].notna())
            comparison.loc[mask, 'energy_diff_percent'] = (
                (comparison.loc[mask, 'energy_diff_kwh'] / comparison.loc[mask, 'bms_energy_kwh'] * 100)
            )
            
            return comparison
            
        except Exception as e:
            # logger.error(f"Error comparing sources: {e}")
            return pd.DataFrame()
    
    @staticmethod
    def _generate_summary(cms_data: pd.DataFrame, bms_data: pd.DataFrame, comparison: pd.DataFrame) -> Dict[str, Any]:
        """
        Generate summary statistics for comparison.
        """
        summary = {
            'total_vehicles': len(comparison) if not comparison.empty else 0,
            'cms_total_energy': cms_data['total_energy_kwh'].sum() if not cms_data.empty else 0,
            'bms_total_energy': bms_data['total_energy_kwh'].sum() if not bms_data.empty else 0,
            'cms_avg_energy_per_vehicle': cms_data['total_energy_kwh'].mean() if not cms_data.empty else 0,
            'bms_avg_energy_per_vehicle': bms_data['total_energy_kwh'].mean() if not bms_data.empty else 0,
        }
        
        if not comparison.empty:
            summary['avg_discrepancy_kwh'] = comparison['energy_diff_kwh'].mean()
            summary['avg_discrepancy_percent'] = comparison['energy_diff_percent'].mean()
            summary['max_discrepancy_kwh'] = comparison['energy_diff_kwh'].abs().max()
            try:
                max_idx = comparison['energy_diff_kwh'].abs().idxmax()
                summary['max_discrepancy_vehicle'] = comparison.loc[max_idx, 'registration_number']
                summary['max_discrepancy_percent'] = abs(comparison.loc[max_idx, 'energy_diff_percent']) if pd.notna(comparison.loc[max_idx, 'energy_diff_percent']) else np.nan
            except Exception:
                summary['max_discrepancy_vehicle'] = None
                summary['max_discrepancy_percent'] = np.nan
        else:
            summary['avg_discrepancy_kwh'] = 0
            summary['avg_discrepancy_percent'] = 0
            summary['max_discrepancy_kwh'] = 0
            summary['max_discrepancy_vehicle'] = None
        
        return summary
    
    @staticmethod
    def _identify_discrepancies(comparison: pd.DataFrame, summary: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Identify significant discrepancies between CMS and BMS data.
        
        Flags records where difference exceeds threshold.
        """
        if comparison.empty:
            return []
        
        threshold_percent = 10.0  # Flag if difference > 10%
        discrepancies = []
        
        for idx, row in comparison.iterrows():
            energy_diff_pct = row.get('energy_diff_percent')
            
            if pd.notna(energy_diff_pct) and abs(energy_diff_pct) > threshold_percent:
                discrepancies.append({
                    'vehicle_no': row.get('registration_number'),
                    'cms_energy_kwh': row.get('cms_energy_kwh'),
                    'bms_energy_kwh': row.get('bms_energy_kwh'),
                    'difference_kwh': row.get('energy_diff_kwh'),
                    'difference_percent': energy_diff_pct,
                    'severity': 'high' if abs(energy_diff_pct) > 20 else 'medium',
                    'soc_discharge': row.get('soc_discharge'),
                    'battery_capacity': row.get('battery_capacity_kwh'),
                    'avg_temperature': row.get('avg_temperature')
                })
        
        return discrepancies
