"""
Trip Report Orchestrator
========================
Main service that coordinates all trip calculation and reporting.
"""

import logging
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
    """
    
    def __init__(self):
        self.telemetry_fetcher = TelemetryFetcher()
        self.trip_calculator = TripCalculator()
        self.merger = ManualEntryMerger()
        self.report_generator = ReportGenerator()
    
    def generate_report(
        self,
        start_date: date,
        end_date: date,
        report_type: str = 'daily',
        vehicle_no: Optional[str] = None,
        save_to_db: bool = True,
        use_cached: bool = True,
        lookback_days: int = 3
    ) -> BytesIO:
        """
        Generate comprehensive trip report.
        
        Args:
            start_date: Start date for report
            end_date: End date for report
            report_type: Type of report ('daily', 'weekly', 'monthly')
            vehicle_no: Optional specific vehicle number
            save_to_db: Whether to save calculated trips to database
            use_cached: If True, use cached database data instead of fetching from API (MUCH faster)
            lookback_days: Number of days to look back before start_date to catch incomplete trips (default: 3)
            
        Returns:
            BytesIO object containing Excel report
        """
        logger.info(f"Starting report generation: {start_date} to {end_date}, type: {report_type}, cached: {use_cached}")
        
        import time
        from datetime import timedelta
        t_total_start = time.time()
        
        try:
            # Step 1: Get trip data (from cache or API)
            logger.info("Step 1: Retrieving trip data")
            if use_cached:
                logger.info(f"Using cached data from database (FAST MODE) for {start_date} to {end_date}")
                t_cache = time.time()
                merged_trips = self.get_merged_trips(start_date, end_date, vehicle_no)
                logger.info(f"⏱️ Cache retrieval: {time.time() - t_cache:.2f}s - Retrieved {len(merged_trips)} trips")
            else:
                logger.info("Fetching from API (SLOW MODE)")
                
                # Calculate extended date range with lookback for incomplete trips
                extended_start_date = start_date - timedelta(days=lookback_days)
                logger.info(f"📅 Using lookback period: {lookback_days} days (fetching from {extended_start_date} to {end_date})")
                logger.info(f"   This ensures trips starting before {start_date} but completing after are captured")
                
                # Fetch telemetry
                if use_cached:
                    logger.info(f"Using cached data from database (FAST MODE) for {start_date} to {end_date}")
                    t_cache = time.time()
                    merged_trips = self.get_merged_trips(start_date, end_date, vehicle_no)
                    logger.info(f"⏱️ Cache retrieval: {time.time() - t_cache:.2f}s - Retrieved {len(merged_trips)} trips")
                else:
                    logger.info("Fetching from API (SLOW MODE)")
                    # Calculate extended date range with lookback for incomplete trips
                    extended_start_date = start_date - timedelta(days=lookback_days)
                    logger.info(f"\U0001F4C5 Using lookback period: {lookback_days} days (fetching from {extended_start_date} to {end_date})")
                    logger.info(f"   This ensures trips starting before {start_date} but completing after are captured")

                    # Fetch telemetry in 7-day chunks, accumulate for the whole period
                    t_fetch = time.time()
                    import pandas as pd
                    telemetry_chunks = []
                    chunk_start = extended_start_date
                    while chunk_start <= end_date:
                        chunk_end = min(chunk_start + timedelta(days=6), end_date)
                        logger.info(f"Fetching telemetry chunk: {chunk_start} to {chunk_end}")
                        chunk_df = self.telemetry_fetcher.fetch_range(chunk_start, chunk_end, vehicle_no)
                        if not chunk_df.empty:
                            telemetry_chunks.append(chunk_df)
                        chunk_start = chunk_end + timedelta(days=1)
                    if not telemetry_chunks:
                        logger.warning(f"❌ No telemetry data found for {start_date} to {end_date}")
                        return self._generate_empty_report(start_date, end_date, report_type)
                    telemetry_df = pd.concat(telemetry_chunks, ignore_index=True)
                    logger.info(f"⏱️ API fetch: {time.time() - t_fetch:.2f}s")
                    logger.info(f"✅ Fetched {len(telemetry_df)} telemetry records for {telemetry_df['vehicle_no'].nunique()} vehicles (all chunks combined)")

                    # Step 2: Calculate trips
                    logger.info("Step 2: Calculating trips from telemetry")
                    t_calc = time.time()
                    calculated_trips = self.trip_calculator.calculate_trips(telemetry_df)
                    logger.info(f"⏱️ Trip calculation: {time.time() - t_calc:.2f}s")

                    if not calculated_trips:
                        logger.warning(f"❌ No complete trips calculated from {len(telemetry_df)} records")
                        logger.warning(f"Check: Vehicle sequence may not match Manawar→Julwaniya→Dhule→Manawar")
                        return self._generate_empty_report(start_date, end_date, report_type)

                    logger.info(f"✅ Calculated {len(calculated_trips)} complete trips (includes lookback period)")

                    # SKIP filtering: include all calculated trips, even if they end outside the requested date range
                    logger.info(f"\U0001F4CA Skipping trip end-date filtering: including all {len(calculated_trips)} calculated trips in report")
                    logger.info(f"⏱️ API fetch: {time.time() - t_fetch:.2f}s")
                    logger.info(f"✅ Fetched {len(telemetry_df)} telemetry records for {telemetry_df['vehicle_no'].nunique()} vehicles (all chunks combined)")

                    # Step 2: Calculate trips
                    logger.info("Step 2: Calculating trips from telemetry")
                    t_calc = time.time()
                    calculated_trips = self.trip_calculator.calculate_trips(telemetry_df)
                    logger.info(f"⏱️ Trip calculation: {time.time() - t_calc:.2f}s")

                    if not calculated_trips:
                        logger.warning(f"❌ No complete trips calculated from {len(telemetry_df)} records")
                        logger.warning(f"Check: Vehicle sequence may not match Manawar→Julwaniya→Dhule→Manawar")
                        return self._generate_empty_report(start_date, end_date, report_type)

                    logger.info(f"✅ Calculated {len(calculated_trips)} complete trips (includes lookback period)")

                    # SKIP filtering: include all calculated trips, even if they end outside the requested date range
                    logger.info(f"\U0001F4CA Skipping trip end-date filtering: including all {len(calculated_trips)} calculated trips in report")

                # Step 3: Merge with manual entries
                logger.info("Step 3: Merging with manual entries")
                t_merge = time.time()
                merged_trips = self.merger.merge_trips_with_logs(
                    calculated_trips,
                    start_date,
                    end_date
                )
                logger.info(f"⏱️ Merging: {time.time() - t_merge:.2f}s - Merged {len(merged_trips)} trips")

                # Step 4: Save to database if requested
                if save_to_db:
                    logger.info("Step 4: Saving calculated trips to database")
                    t_save = time.time()
                    saved_count = self.merger.save_calculated_trips(calculated_trips)
                    logger.info(f"⏱️ Database save: {time.time() - t_save:.2f}s - Saved {saved_count} trips")

            # Step 5: Generate Excel report
            logger.info("Step 5: Generating Excel report")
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
            logger.info(f"✅ Report generation completed in {time.time() - t_total_start:.2f}s total")
            return excel_file
            
        except Exception as e:
            logger.error(f"Error generating report: {e}", exc_info=True)
            raise
    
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
        
        # Query from database (instant, no API call)
        # Use dhar_reach_time (trip end) for filtering, to include lookback trips
        query = CalculatedTrip.objects.filter(
            dhar_reach_time__date__gte=start_date,
            dhar_reach_time__date__lte=end_date
        )
        if vehicle_no:
            query = query.filter(vehicle_no=vehicle_no)
        calculated_trips_qs = query.values()  # Convert to dict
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
