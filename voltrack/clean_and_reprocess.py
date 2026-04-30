#!/usr/bin/env python3
"""
Script to delete MIS data up to February and restart processing from Feb 1 - Mar 31, 2026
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
    print("=== MIS Data Cleanup and Reprocessing ===")
    
    # Define dates
    jan_cutoff = date(2026, 2, 1)
    start_date = date(2026, 2, 1) 
    end_date = date(2026, 3, 31)
    
    # Check current data
    print(f"\n=== Current Data Counts ===")
    print(f"VehicleTripState total: {VehicleTripState.objects.count()}")
    print(f"CalculatedTrip total: {CalculatedTrip.objects.count()}")
    
    # Check data to be deleted (Feb-March only, keep January)
    states_to_delete = VehicleTripState.objects.filter(state_date__gte=jan_cutoff).count()
    trips_to_delete = CalculatedTrip.objects.filter(log_date__gte=jan_cutoff).count()
    
    print(f"\n=== Data to be deleted (Feb-March only, February was interrupted) ===")
    print(f"VehicleTripState records: {states_to_delete}")
    print(f"CalculatedTrip records: {trips_to_delete}")
    
    # Check data to be preserved (January only)
    states_to_keep = VehicleTripState.objects.filter(state_date__lt=jan_cutoff).count()
    trips_to_keep = CalculatedTrip.objects.filter(log_date__lt=jan_cutoff).count()
    
    print(f"\n=== Data to be preserved (January - completed successfully) ===")
    print(f"VehicleTripState records: {states_to_keep}")
    print(f"CalculatedTrip records: {trips_to_keep}")
    
    # Confirm deletion
    response = input(f"\nDelete {states_to_delete + trips_to_delete} Feb-March records? Keep January data (yes/no): ")
    if response.lower() != 'yes':
        print("Operation cancelled.")
        return
    
    # Delete Feb-March data only (keep January)
    print("\n=== Deleting Feb-March Data ===")
    deleted_states = VehicleTripState.objects.filter(state_date__gte=jan_cutoff).delete()
    print(f"Deleted VehicleTripState records: {deleted_states[0]}")
    
    deleted_trips = CalculatedTrip.objects.filter(log_date__gte=jan_cutoff).delete()
    print(f"Deleted CalculatedTrip records: {deleted_trips[0]}")
    
    # Verify deletion
    print(f"\n=== After Deletion ===")
    print(f"VehicleTripState total: {VehicleTripState.objects.count()}")
    print(f"CalculatedTrip total: {CalculatedTrip.objects.count()}")
    
    # Start reprocessing
    print(f"\n=== Starting Reprocessing: {start_date} to {end_date} (Keep January) ===")
    print(f"Fleet size: {len(KNOWN_FLEET)} vehicles")
    
    orchestrator = IncrementalTripOrchestrator()
    
    try:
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
        return
    
    # Final counts
    print(f"\n=== Final Data Counts ===")
    print(f"VehicleTripState total: {VehicleTripState.objects.count()}")
    print(f"CalculatedTrip total: {CalculatedTrip.objects.count()}")

if __name__ == '__main__':
    main()