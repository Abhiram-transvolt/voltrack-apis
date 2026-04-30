#!/usr/bin/env python3
"""
Resume MIS processing from February 4, 2026 through March 31, 2026
Ensures no trip data is lost by starting from last_completed_date - 1
"""
import os
import sys
import django
from datetime import date

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'voltrack.settings')
sys.path.insert(0, '/home/anshit/voltrack/voltrack')
django.setup()

# Import models and services
from mis.models import VehicleTripState, CalculatedTrip
from mis.services.incremental_trip_orchestrator import IncrementalTripOrchestrator
from voltrack.vendor_config import KNOWN_FLEET

def main():
    print("=== MIS Processing Continuation ===")
    
    # Resume from Feb 6 (Feb 5 already completed)  
    start_date = date(2026, 2, 6)  
    end_date = date(2026, 3, 31)
    
    print(f"\n=== Current Data Status ===")
    print(f"VehicleTripState total: {VehicleTripState.objects.count()}")
    print(f"CalculatedTrip total: {CalculatedTrip.objects.count()}")
    
    # Check existing data in target range
    existing_states = VehicleTripState.objects.filter(
        state_date__gte=start_date, 
        state_date__lte=end_date
    ).count()
    existing_trips = CalculatedTrip.objects.filter(
        log_date__gte=start_date,
        log_date__lte=end_date  
    ).count()
    
    print(f"\n=== Existing Data in Range {start_date} to {end_date} ===")
    print(f"VehicleTripState records: {existing_states}")
    print(f"CalculatedTrip records: {existing_trips}")
    
    print(f"\n=== Starting Continuation Processing ===")
    print(f"Date range: {start_date} to {end_date}")
    print(f"Fleet size: {len(KNOWN_FLEET)} vehicles")
    print(f"Strategy: Incremental processing (will merge with existing data)")
    
    orchestrator = IncrementalTripOrchestrator()
    
    try:
        print(f"\n🔄 Processing {start_date} through {end_date}...")
        trips = orchestrator.process_date_range(
            start_date=start_date,
            end_date=end_date, 
            vehicle_list=KNOWN_FLEET,
            save_to_db=True
        )
        
        print(f"\n=== Processing Complete ===")
        print(f"Total trips calculated: {len(trips)}")
        
    except Exception as e:
        print(f"\n=== Processing Error ===")
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # Final counts
    print(f"\n=== Final Data Counts ===")
    print(f"VehicleTripState total: {VehicleTripState.objects.count()}")
    print(f"CalculatedTrip total: {CalculatedTrip.objects.count()}")
    
    # Check completion
    feb_trips = CalculatedTrip.objects.filter(
        log_date__gte=date(2026, 2, 1),
        log_date__lt=date(2026, 3, 1)
    ).count()
    mar_trips = CalculatedTrip.objects.filter(
        log_date__gte=date(2026, 3, 1),
        log_date__lt=date(2026, 4, 1)  
    ).count()
    
    print(f"\n=== Monthly Summary ===")
    print(f"February trips: {feb_trips}")
    print(f"March trips: {mar_trips}")
    print(f"✅ Processing continuation completed successfully!")

if __name__ == '__main__':
    main()