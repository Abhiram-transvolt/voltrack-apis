"""
Trip Report Orchestrator
========================
Main service that coordinates all trip calculation and reporting.
Updated with smart lookback - only fetches historical data for incomplete trips.
Enhanced with memory management and detailed performance logging.
"""

import logging
import pandas as pd
import gc
import os
from datetime import date, datetime, timedelta
from typing import List, Dict, Any, Optional
from io import BytesIO

from .telemetry_fetcher import TelemetryFetcher
from .trip_calculator_service import TripCalculator
from .manual_entry_merger import ManualEntryMerger
from .report_generator_fast import ReportGenerator

logger = logging.getLogger(__name__)


class TripReportOrchestrator:
    """
    Main orchestrator for trip calculation and reporting.
    Coordinates all services to generate comprehensive reports.
    Enhanced with memory management and performance monitoring.
    """
    
    def __init__(self):
        self.telemetry_fetcher = TelemetryFetcher()
        self.trip_calculator = TripCalculator()
        self.merger = ManualEntryMerger()
        self.report_generator = ReportGenerator()
        
    def _log_memory_usage(self, stage: str, logger_instance: logging.Logger = None) -> None:
        """
        Log current memory usage with stage identifier.
        
        Args:
            stage: Description of the current processing stage
            logger_instance: Logger to use (defaults to module logger)
        """
        if logger_instance is None:
            logger_instance = logger
            
        try:
            import psutil
            process = psutil.Process(os.getpid())
            memory_mb = process.memory_info().rss / 1024 / 1024
            logger_instance.info(f"📊 Memory usage at {stage}: {memory_mb:.1f} MB")
        except ImportError:
            logger_instance.debug(f"📈 Memory monitoring at {stage} (psutil not available)")
        except Exception as e:
            logger_instance.debug(f"⚠️ Memory monitoring failed at {stage}: {e}")
    
    def _force_garbage_collection(self, stage: str) -> None:
        """
        Force garbage collection and log the action.
        
        Args:
            stage: Description of when GC is being triggered
        """
        logger.debug(f"🗑️ Triggering garbage collection at {stage}")
        collected = gc.collect()
        if collected > 0:
            logger.info(f"🗑️ Garbage collected {collected} objects at {stage}")
    
    def generate_report(
        self,
        start_date: date,
        end_date: date,
        report_type: str = 'daily',
        vehicle_no: Optional[str] = None,
        save_to_db: bool = True,
        use_cached: bool = True,
        lookback_days: int = 5
    ) -> BytesIO:
        """
        Generate comprehensive trip report with smart lookback.
        
        Args:
            start_date: Start date for report
            end_date: End date for report
            report_type: Type of report ('daily', 'weekly', 'monthly')
            vehicle_no: Optional specific vehicle number
            save_to_db: Whether to save calculated trips to database
            use_cached: If True, use cached database data instead of fetching from API
            lookback_days: Maximum days to look back for incomplete trips
            
        Returns:
            BytesIO object containing Excel report
        """
        logger.info(f"🚀 [Orchestrator] Starting report generation: {start_date} to {end_date}, type: {report_type}, cached: {use_cached}")
        logger.info(f"📋 [Orchestrator] Parameters - vehicle: {vehicle_no}, save_to_db: {save_to_db}, lookback_days: {lookback_days}")
        
        import time
        t_total_start = time.time()
        
        # Log initial memory usage
        self._log_memory_usage("start")
        
        try:
            if use_cached:
                logger.info("📦 [Orchestrator] Step 1: Using cached data from database (FAST MODE) 🚀")
                t_cache = time.time()
                merged_trips = self.get_merged_trips(start_date, end_date, vehicle_no)
                logger.info(f"⏱️ [Orchestrator] Cache retrieval: {time.time() - t_cache:.2f}s - Retrieved {len(merged_trips)} trips")
                self._log_memory_usage("after_cache_retrieval")
            else:
                logger.info("🔄 [Orchestrator] Step 1: Fetching from API with SMART LOOKBACK (SLOW MODE) 🔄")
                
                # Fetch initial data in chunks (no lookback yet)
                t_fetch = time.time()
                CHUNK_SIZE_DAYS = 7
                logger.info(f"📊 [Orchestrator] Fetching initial data in {CHUNK_SIZE_DAYS}-day chunks: {start_date} to {end_date}")
                
                telemetry_chunks = []
                chunk_start = start_date
                
                while chunk_start <= end_date:
                    chunk_end = min(chunk_start + timedelta(days=CHUNK_SIZE_DAYS - 1), end_date)
                    logger.info(f"  📦 Fetching chunk: {chunk_start} to {chunk_end}")
                    
                    try:
                        chunk_df = self.telemetry_fetcher.fetch_range(chunk_start, chunk_end, vehicle_no)
                        if not chunk_df.empty:
                            telemetry_chunks.append(chunk_df)
                            logger.info(f"    ✅ {len(chunk_df)} records ({chunk_df['vehicle_no'].nunique()} vehicles)")
                        else:
                            logger.info(f"    ⚪ No data in this chunk")
                    except Exception as e:
                        logger.error(f"    ❌ Error fetching chunk: {e}")
                    
                    chunk_start = chunk_end + timedelta(days=1)
                    
                    # Force GC every few chunks to prevent memory buildup
                    if len(telemetry_chunks) % 3 == 0:
                        self._force_garbage_collection(f"after_{len(telemetry_chunks)}_chunks")
                
                if not telemetry_chunks:
                    logger.warning(f"❌ No telemetry data found for {start_date} to {end_date}")
                    return self._generate_empty_report(start_date, end_date, report_type)
                
                telemetry_df = pd.concat(telemetry_chunks, ignore_index=True)
                logger.info(f"✅ Fetched {len(telemetry_df)} initial telemetry records for {telemetry_df['vehicle_no'].nunique()} vehicles")
                
                # Clean up chunks to free memory
                del telemetry_chunks
                self._force_garbage_collection("after_chunk_concat")
                self._log_memory_usage("after_initial_fetch")
                
                # Process initial data to check for incomplete trips
                logger.info("Step 2: Checking for incomplete trips... 🔎")
                telemetry_df = self.trip_calculator.geofence_processor.process_telemetry(telemetry_df)
                intervals_df = self.trip_calculator.geofence_processor.build_intervals(telemetry_df)
                
                if intervals_df.empty:
                    logger.warning("No valid intervals found in initial data")
                    return self._generate_empty_report(start_date, end_date, report_type)
                
                self._log_memory_usage("after_geofence_processing")
                
                # Smart lookback: only fetch historical data for vehicles that need it
                telemetry_df = self._smart_lookback(
                    telemetry_df, 
                    intervals_df, 
                    start_date, 
                    lookback_days,
                    vehicle_no
                )
                
                logger.info(f"⏱️ Total fetch time (including smart lookback): {time.time() - t_fetch:.2f}s")
                self._log_memory_usage("after_smart_lookback")
                
                # Step 3: Calculate trips from complete data
                logger.info("Step 3: Calculating trips from complete telemetry 🧮")
                t_calc = time.time()
                calculated_trips = self.trip_calculator.calculate_trips(telemetry_df)
                logger.info(f"⏱️ Trip calculation: {time.time() - t_calc:.2f}s")

                if not calculated_trips:
                    logger.warning(f"❌ No complete trips calculated from {len(telemetry_df)} records")
                    logger.warning(f"Check: Vehicle sequence may not match Manawar→Julwaniya→Dhule→Manawar")
                    return self._generate_empty_report(start_date, end_date, report_type)

                logger.info(f"✅ Calculated {len(calculated_trips)} complete trips")
                
                # Clean up large telemetry_df
                del telemetry_df
                self._force_garbage_collection("after_trip_calculation")
                self._log_memory_usage("after_trip_calculation")

                # Step 4: Merge with manual entries
                logger.info("Step 4: Merging with manual entries 🔗")
                t_merge = time.time()
                merged_trips = self.merger.merge_trips_with_logs(
                    calculated_trips,
                    start_date,
                    end_date
                )
                logger.info(f"⏱️ Merging: {time.time() - t_merge:.2f}s - Merged {len(merged_trips)} trips")
                self._log_memory_usage("after_merge")

                # Step 5: Save to database if requested
                if save_to_db:
                    logger.info("Step 5: Saving calculated trips to database 💾")
                    t_save = time.time()
                    saved_count = self.merger.save_calculated_trips(calculated_trips)
                    logger.info(f"⏱️ Database save: {time.time() - t_save:.2f}s - Saved {saved_count} trips")
                    self._log_memory_usage("after_database_save")

            # Step 6: Generate Excel report
            logger.info("Step 6: Generating Excel report 📊")
            t_excel = time.time()
            if report_type == 'daily':
                excel_file = self.report_generator.generate_daily_report(
                    merged_trips,
                    start_date
                )
            elif report_type == 'weekly':
                excel_file = self.report_generator.generate_weekly_report(
                    merged_trips,
                    start_date,
                    end_date
                )
            elif report_type == 'monthly':
                excel_file = self.report_generator.generate_monthly_report(
                    merged_trips,
                    start_date.year,
                    start_date.month
                )
            else:
                raise ValueError(f"Invalid report type: {report_type}")

            logger.info(f"⏱️ Excel generation: {time.time() - t_excel:.2f}s")
            
            # Final cleanup
            del merged_trips
            self._force_garbage_collection("final_cleanup")
            self._log_memory_usage("after_excel_generation")
            
            logger.info(f"✅ Report generation completed in {time.time() - t_total_start:.2f}s total")
            return excel_file
            
        except Exception as e:
            logger.error(f"Error generating report: {e}", exc_info=True)
            raise
    
    def _smart_lookback(
        self,
        initial_telemetry: pd.DataFrame,
        intervals_df: pd.DataFrame,
        start_date: date,
        max_lookback_days: int,
        vehicle_filter: Optional[str] = None
    ) -> pd.DataFrame:
        """
        Smart lookback: For vehicles whose FIRST visit is not Manawar,
        find the LATEST Manawar in lookback period and include data from there.
        
        Simple logic:
        1. If first visit != Manawar, trip started before start_date
        2. Look in lookback data for latest Manawar
        3. Include all data from that Manawar onwards
        
        Args:
            initial_telemetry: Already fetched telemetry
            intervals_df: Processed intervals from initial data
            start_date: Original start date requested
            max_lookback_days: Maximum days to look back
            vehicle_filter: Optional vehicle number filter
            
        Returns:
            Combined telemetry with data needed to complete incomplete trips
        """
        # Check which vehicles have incomplete first trip
        vehicle_list = intervals_df['vehicle_no'].unique()
        logger.info(f"📊 Checking {len(vehicle_list)} vehicles for incomplete trips...")
        
        vehicles_needing_lookback = []
        
        for vehicle_no in vehicle_list:
            vehicle_intervals = intervals_df[intervals_df['vehicle_no'] == vehicle_no]
            visits = self.trip_calculator.geofence_processor.build_cluster_visits(vehicle_intervals)
            
            if not visits:
                continue
            
            first_visit = visits[0]['cluster']
            
            if first_visit == "Manawar":
                logger.debug(f"  {vehicle_no}: First visit is Manawar ✓")
            else:
                logger.info(f"  {vehicle_no}: First visit is '{first_visit}' ✗ (trip started before {start_date})")
                vehicles_needing_lookback.append(vehicle_no)
        
        if not vehicles_needing_lookback:
            logger.info(f"✅ All vehicles start with Manawar - no lookback needed!")
            return initial_telemetry
        
        logger.info(f"📈 {len(vehicles_needing_lookback)} vehicles need lookback")
        
        # Fetch lookback data in chunks
        CHUNK_SIZE_DAYS = 7
        lookback_chunks = []
        lookback_start = start_date - timedelta(days=max_lookback_days)
        lookback_end = start_date - timedelta(days=1)
        
        chunk_start = lookback_start
        while chunk_start <= lookback_end:
            chunk_end = min(chunk_start + timedelta(days=CHUNK_SIZE_DAYS - 1), lookback_end)
            logger.info(f"  Fetching lookback: {chunk_start} to {chunk_end}")
            
            try:
                chunk_df = self.telemetry_fetcher.fetch_range(chunk_start, chunk_end, vehicle_filter)
                if not chunk_df.empty:
                    # Only keep data for vehicles that need it
                    chunk_df = chunk_df[chunk_df['vehicle_no'].isin(vehicles_needing_lookback)]
                    if not chunk_df.empty:
                        lookback_chunks.append(chunk_df)
                        logger.info(f"    ✓ {len(chunk_df)} records")
            except Exception as e:
                logger.error(f"    ✗ Error: {e}")
            
            chunk_start = chunk_end + timedelta(days=1)
        
        if not lookback_chunks:
            logger.warning("⚠️ No lookback data found")
            return initial_telemetry
        
        lookback_data = pd.concat(lookback_chunks, ignore_index=True)
        logger.info(f"✅ Fetched {len(lookback_data)} lookback records")
        
        # For each vehicle, find the LATEST Manawar in LOOKBACK ONLY
        logger.info("🔍 Finding latest Manawar in lookback for each vehicle...")
        filtered_data = []
        
        for vehicle_no in vehicles_needing_lookback:
            vehicle_lookback = lookback_data[lookback_data['vehicle_no'] == vehicle_no]
            
            if vehicle_lookback.empty:
                logger.warning(f"  {vehicle_no}: No lookback data")
                continue
            
            # Process ONLY lookback data to find Manawar
            vehicle_lookback_processed = self.trip_calculator.geofence_processor.process_telemetry(vehicle_lookback)
            vehicle_lookback_intervals = self.trip_calculator.geofence_processor.build_intervals(vehicle_lookback_processed)
            vehicle_lookback_visits = self.trip_calculator.geofence_processor.build_cluster_visits(vehicle_lookback_intervals)
            
            # Find ALL Manawar visits in lookback
            manawar_visits = [v for v in vehicle_lookback_visits if v['cluster'] == 'Manawar']
            
            if not manawar_visits:
                logger.warning(f"  {vehicle_no}: No Manawar in lookback period")
                continue
            
            # Take the LATEST (last) Manawar in lookback
            latest_manawar = manawar_visits[-1]
            trip_start_ts = latest_manawar['start_ts']
            
            logger.info(f"  {vehicle_no}: ✓ Latest Manawar at {trip_start_ts}")
            
            # Include all lookback data from this Manawar onwards
            vehicle_lookback_filtered = vehicle_lookback[
                vehicle_lookback['last_connected'] >= trip_start_ts
            ]
            
            logger.info(f"    Including {len(vehicle_lookback_filtered)} lookback records")
            filtered_data.append(vehicle_lookback_filtered)
        
        # Combine: initial + filtered lookback
        if filtered_data:
            result = pd.concat(
                [initial_telemetry] + filtered_data, 
                ignore_index=True
            ).drop_duplicates(
                subset=['vehicle_no', 'last_connected'], 
                keep='first'
            ).sort_values(['vehicle_no', 'last_connected']).reset_index(drop=True)
            
            added = len(result) - len(initial_telemetry)
            logger.info(f"✅ Smart lookback complete: Added {added} records for {len(filtered_data)} vehicles")
            return result
        else:
            logger.warning("⚠️ No valid trip starts found in lookback")
            return initial_telemetry
    
    def calculate_and_save_trips(
        self,
        start_date: date,
        end_date: date,
        vehicle_no: Optional[str] = None
    ) -> int:
        """
        Calculate trips and save to database without generating report.
        
        Args:
            start_date: Start date
            end_date: End date
            vehicle_no: Optional specific vehicle
            
        Returns:
            Number of trips saved
        """
        logger.info(f"Calculating and saving trips: {start_date} to {end_date}")
        
        try:
            # Fetch telemetry
            telemetry_df = self.telemetry_fetcher.fetch_range(
                start_date,
                end_date,
                vehicle_no
            )
            
            if telemetry_df.empty:
                logger.warning("No telemetry data found")
                return 0
            
            # Calculate trips
            calculated_trips = self.trip_calculator.calculate_trips(telemetry_df)
            
            if not calculated_trips:
                logger.warning("No trips calculated")
                return 0
            
            # Save to database
            saved_count = self.merger.save_calculated_trips(calculated_trips)
            
            logger.info(f"Calculated and saved {saved_count} trips")
            return saved_count
            
        except Exception as e:
            logger.error(f"Error calculating trips: {e}", exc_info=True)
            raise
    
    def get_merged_trips(
        self,
        start_date: date,
        end_date: date,
        vehicle_no: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Get merged trip data from DATABASE (NO API CALLS - FAST).
        
        Args:
            start_date: Start date
            end_date: End date
            vehicle_no: Optional specific vehicle
            
        Returns:
            List of merged trip dictionaries from cache
        """
        import time
        t_start = time.time()
        
        from ..models import CalculatedTrip, DailyLog
        
        # Query from database
        # Use log_date as the canonical day key for reports (aligns with manual logs)
        query = CalculatedTrip.objects.filter(
            log_date__gte=start_date,
            log_date__lte=end_date
        )
        if vehicle_no:
            # Normalize filter to match stored format (uppercase, remove non-alphanumerics)
            from .manual_entry_merger import normalize_vehicle_no
            norm_v = normalize_vehicle_no(vehicle_no)
            query = query.filter(vehicle_no=norm_v)
        calculated_trips_qs = query.values()
        calculated_trips = list(calculated_trips_qs)
        
        logger.info(f"Retrieved {len(calculated_trips)} trips from database cache in {time.time()-t_start:.2f}s")
        
        if not calculated_trips:
            return []
        
        # Merge with manual logs
        merged_trips = self.merger.merge_trips_with_logs(
            calculated_trips,
            start_date,
            end_date
        )
        
        logger.info(f"Merged trips: {len(merged_trips)} in total {time.time()-t_start:.2f}s")
        return merged_trips

    def calculate_trips_with_lookback(
        self,
        start_date: date,
        end_date: date,
        vehicle_no: Optional[str] = None,
        lookback_days: int = 5,
    ) -> List[Dict[str, Any]]:
        """Calculate trips using smart lookback and return calculated trips (no DB writes).

        This mirrors the fetch + smart lookback + calculation flow in generate_report when
        use_cached=False, but returns raw calculated trips for custom save flows.
        """
        logger.info(
            f"Calculating trips with lookback: {start_date} to {end_date}, lookback={lookback_days}"
        )
        # Fetch initial data in chunks
        CHUNK_SIZE_DAYS = 7
        telemetry_chunks = []
        chunk_start = start_date
        while chunk_start <= end_date:
            chunk_end = min(chunk_start + timedelta(days=CHUNK_SIZE_DAYS - 1), end_date)
            try:
                chunk_df = self.telemetry_fetcher.fetch_range(chunk_start, chunk_end, vehicle_no)
                if not chunk_df.empty:
                    telemetry_chunks.append(chunk_df)
            except Exception as e:
                logger.error(f"Error fetching chunk {chunk_start}..{chunk_end}: {e}")
            chunk_start = chunk_end + timedelta(days=1)

        if not telemetry_chunks:
            logger.warning("No telemetry for requested range")
            return []

        telemetry_df = pd.concat(telemetry_chunks, ignore_index=True)
        telemetry_df = self.trip_calculator.geofence_processor.process_telemetry(telemetry_df)
        intervals_df = self.trip_calculator.geofence_processor.build_intervals(telemetry_df)
        if intervals_df.empty:
            logger.warning("No intervals built from telemetry")
            return []

        telemetry_df = self._smart_lookback(
            telemetry_df,
            intervals_df,
            start_date,
            lookback_days,
            vehicle_no,
        )

        calculated_trips = self.trip_calculator.calculate_trips(telemetry_df)
        logger.info(f"Calculated {len(calculated_trips)} trips with lookback")
        return calculated_trips
    
    def _generate_empty_report(
        self,
        start_date: date,
        end_date: date,
        report_type: str
    ) -> BytesIO:
        """Generate empty report when no data available."""
        logger.info("Generating empty report")
        
        if report_type == 'daily':
            return self.report_generator.generate_daily_report([], start_date)
        elif report_type == 'weekly':
            return self.report_generator.generate_weekly_report([], start_date, end_date)
        elif report_type == 'monthly':
            return self.report_generator.generate_monthly_report(
                [],
                start_date.year,
                start_date.month
            )
        else:
            return self.report_generator.generate_weekly_report([], start_date, end_date)