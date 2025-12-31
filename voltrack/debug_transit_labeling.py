#!/usr/bin/env python
"""
Debug script to test transit phase labeling
"""

import os
import sys
import django
from django.conf import settings

# Set up Django environment
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'voltrack.settings')
sys.path.append('/home/anshit/voltrack_new/voltrack')
django.setup()

from livetracker.route_timeline import _label_transit_phases, _zone_from_phase

def test_transit_labeling():
    """Test the transit phase labeling function directly."""
    
    # Create mock timeline with transit phases
    mock_timeline = [
        {'phase': 'manawar_yard', 'start': '08:00', 'duration_seconds': 1800},
        {'phase': 'manawar_loading', 'start': '08:30', 'duration_seconds': 3600},
        {'phase': 'transit', 'start': '09:30', 'duration_seconds': 7200},  # Should become manawar_to_jhulwania
        {'phase': 'jhulwania_yard', 'start': '11:30', 'duration_seconds': 900},
        {'phase': 'jhulwania_charging', 'start': '11:45', 'duration_seconds': 1800},
        {'phase': 'transit', 'start': '12:15', 'duration_seconds': 5400},  # Should become jhulwania_to_maha_border
        {'phase': 'maha_border', 'start': '13:45', 'duration_seconds': 1200},
        {'phase': 'transit', 'start': '14:05', 'duration_seconds': 3600},  # Should become maha_border_to_dhule
        {'phase': 'dhule_yard', 'start': '15:05', 'duration_seconds': 600},
        {'phase': 'dhule_unloading', 'start': '15:15', 'duration_seconds': 1800}
    ]
    
    print("=== Before Transit Labeling ===")
    for i, phase in enumerate(mock_timeline):
        print(f"Phase {i}: {phase['phase']} at {phase['start']}")
    
    # Test zone extraction
    print("\n=== Testing Zone Extraction ===")
    test_phases = ['manawar_yard', 'manawar_loading', 'jhulwania_charging', 'maha_border', 'dhule_unloading']
    for phase in test_phases:
        zone = _zone_from_phase(phase)
        print(f"Phase '{phase}' -> Zone '{zone}'")
    
    # Label transit phases
    print("\n=== Labeling Transit Phases ===")
    labeled_timeline = _label_transit_phases(mock_timeline.copy())
    
    print("\n=== After Transit Labeling ===")
    changes_made = False
    for i, (before, after) in enumerate(zip(mock_timeline, labeled_timeline)):
        before_phase = before['phase']
        after_phase = after['phase']
        if before_phase != after_phase:
            print(f"Phase {i}: {before_phase} -> {after_phase} ✅")
            changes_made = True
        else:
            print(f"Phase {i}: {after_phase} (unchanged)")
    
    if not changes_made:
        print("\n❌ No transit phases were renamed!")
        return False
    else:
        print(f"\n✅ Transit labeling successful!")
        return True

if __name__ == "__main__":
    test_transit_labeling()