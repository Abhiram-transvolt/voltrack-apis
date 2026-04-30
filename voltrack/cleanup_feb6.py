#!/usr/bin/env python3
"""
Quick cleanup of partial February 6th data
"""
import os
import sys
import django
from datetime import date

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'voltrack.settings')
sys.path.insert(0, '/home/anshit/voltrack/voltrack')
django.setup()

from mis.models import VehicleTripState, CalculatedTrip

def main():
    feb_6 = date(2026, 2, 6)
    
    print("=== Cleaning partial February 6th data ===")
    
    # Check before cleanup
    states_count = VehicleTripState.objects.filter(state_date=feb_6).count()
    trips_count = CalculatedTrip.objects.filter(log_date=feb_6).count()
    
    print(f"Before cleanup - Feb 6 states: {states_count}")
    print(f"Before cleanup - Feb 6 trips: {trips_count}")
    
    if states_count > 0 or trips_count > 0:
        # Delete partial data
        deleted_states = VehicleTripState.objects.filter(state_date=feb_6).delete()
        deleted_trips = CalculatedTrip.objects.filter(log_date=feb_6).delete()
        
        print(f"Deleted {deleted_states[0]} states")
        print(f"Deleted {deleted_trips[0]} trips")
    
    # Verify cleanup
    final_states = VehicleTripState.objects.filter(state_date=feb_6).count()
    final_trips = CalculatedTrip.objects.filter(log_date=feb_6).count()
    
    print(f"After cleanup - Feb 6 states: {final_states}")
    print(f"After cleanup - Feb 6 trips: {final_trips}")
    
    if final_states == 0 and final_trips == 0:
        print("✅ February 6th cleanup successful - ready for clean restart")
    else:
        print("❌ Cleanup incomplete")

if __name__ == '__main__':
    main()