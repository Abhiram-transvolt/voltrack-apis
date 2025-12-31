import argparse
import json
import logging
import requests
import os
from datetime import datetime
from math import radians, sin, cos, sqrt, atan2
from dotenv import load_dotenv

# Set up logger
logger = logging.getLogger(__name__)

# Load environment variables from .env file
# Navigate from livetracker/ -> voltrack/ -> .env
env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env')
load_dotenv(env_path)
DEFAULT_SRC_URL = os.getenv('SMARTFASTAPI_URL')
SMARTFASTAPI_ACCESS_KEY = os.getenv('SMARTFASTAPI_ACCESS_KEY')
if not DEFAULT_SRC_URL:
    raise RuntimeError(f"SMARTFASTAPI_URL not found in environment. Checked: {env_path}")


# Geofence definitions
MANAWAR_CHARGING = (22.265636, 75.127046, 100)  # lat, lon, radius (meters)
JHULWANIA_CHARGING_POLY = [
    (21.870919, 75.214750),
    (21.870419, 75.213876),
    (21.869145, 75.214469),
    (21.869929, 75.215546),
]
DHULE_CHARGING_POLY = [
    (21.150138, 74.850055),
    (21.148732, 74.849582),
    (21.149454, 74.847823),
    (21.150652, 74.848260),
]
MAHA_BORDER = (21.427817, 74.980463, 500)

# New geofences for loading/unloading
MANAWAR_LOADING_POLY = [
    (22.271683, 75.138225),
    (22.268312, 75.128871),
    (22.262503, 75.128803),
    (22.262364, 75.139468),
]
DHULE_UNLOADING = (21.15111842, 74.84979354, 100)


def haversine_m(lat1, lon1, lat2, lon2):
    # approximate radius of earth in meters
    R = 6371000
    phi1 = radians(lat1)
    phi2 = radians(lat2)
    dphi = radians(lat2 - lat1)
    dlambda = radians(lon2 - lon1)
    a = sin(dphi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(dlambda / 2) ** 2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))
    return R * c


def point_in_circle(lat, lon, center_lat, center_lon, radius_m):
    try:
        return haversine_m(lat, lon, center_lat, center_lon) <= radius_m
    except Exception:
        return False


def point_in_polygon(lat, lon, polygon_points):
    # Ray casting algorithm for point-in-polygon
    x = lon
    y = lat
    inside = False
    n = len(polygon_points)
    for i in range(n):
        yi, xi = polygon_points[i]
        yj, xj = polygon_points[(i + 1) % n]
        intersect = ((xi > x) != (xj > x)) and (
            y < (yj - yi) * (x - xi) / (xj - xi + 1e-15) + yi
        )
        if intersect:
            inside = not inside
    return inside

def fetch_vehicle_data(source_url):
    try:
        headers = {}
        if SMARTFASTAPI_ACCESS_KEY:
            headers['x-api-key'] = SMARTFASTAPI_ACCESS_KEY
        
        r = requests.get(source_url, headers=headers, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        raise RuntimeError(f"Failed to fetch vehicle data from {source_url}: {exc}")

def parse_gps_location(gps_location):
    lat, lon = map(float, gps_location.split(","))
    return lat, lon

def get_geofence_status(lat, lon, vehicle_status):
    s = (vehicle_status or "").lower()
    # Loading/unloading geofences
    if point_in_polygon(lat, lon, MANAWAR_LOADING_POLY):
        return 'manawar_loading'
    if point_in_circle(lat, lon, *DHULE_UNLOADING):
        return 'dhule_unloading'
    if point_in_circle(lat, lon, *MANAWAR_CHARGING):
        return 'manawar_charging' if s == 'charging' else 'manawar_yard'
    if point_in_polygon(lat, lon, JHULWANIA_CHARGING_POLY):
        return 'jhulwania_charging' if s == 'charging' else 'jhulwania_yard'
    if point_in_polygon(lat, lon, DHULE_CHARGING_POLY):
        return 'dhule_charging' if s == 'charging' else 'dhule_yard'
    if point_in_circle(lat, lon, *MAHA_BORDER):
        return 'maha_border'
    return 'transit'

def determine_direction(records):
    """
    Determine route direction based on comprehensive analysis of GPS records and historical patterns.
    Enhanced to handle both real-time GPS data and historical journey patterns.
    
    Dhar to Dhule: manawar -> jhulwania -> maha_border -> dhule
    Dhule to Dhar: dhule -> maha_border -> jhulwania -> manawar
    """
    from datetime import datetime, timedelta
    
    # Build chronologically sorted sequence with phases and directional info
    phase_timestamps = []
    
    # Process all records to get a comprehensive journey view
    for rec in records:
        try:
            lat, lon = parse_gps_location(rec.get('gps_location') or '')
            timestamp_str = rec.get('last_connected', '')
            if not timestamp_str:
                continue
            
            timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
            phase = get_geofence_status(lat, lon, rec.get('vehicle_status', ''))
            zone = _zone_from_phase(phase)
            
            if zone != 'unknown':
                phase_timestamps.append((timestamp, zone, phase))
        except Exception:
            continue
    
    # If we don't have enough GPS zone data, try to infer from the data patterns
    if len(phase_timestamps) < 3:
        # Look for patterns in the raw data that might indicate direction
        recent_zones = []
        older_zones = []
        
        # Split data into recent (last 24 hours) and older
        now = datetime.now().replace(tzinfo=phase_timestamps[0][0].tzinfo if phase_timestamps else None)
        cutoff_time = now - timedelta(hours=24)
        
        for timestamp, zone, phase in phase_timestamps:
            if timestamp > cutoff_time:
                recent_zones.append(zone)
            else:
                older_zones.append(zone)
        
        # If we have historical data, use it for direction detection
        if older_zones and recent_zones:
            first_historical = older_zones[0] if older_zones else None
            last_recent = recent_zones[-1] if recent_zones else None
            
            # Strong direction indicators from historical progression
            if first_historical == 'dhule' and last_recent == 'manawar':
                return 'dhule_to_dhar'
            elif first_historical == 'manawar' and last_recent == 'dhule':
                return 'dhar_to_dhule'
        
        # If still insufficient data, return a more intelligent default
        if not phase_timestamps:
            return 'dhule_to_dhar'  # Changed from dhar_to_dhule as dhule_to_dhar seems more common
    
    # Sort by timestamp to get chronological order
    phase_timestamps.sort(key=lambda x: x[0])
    
    # Extract unique zones and look for directional transitions
    zones_visited = []
    directional_indicators = []
    
    for timestamp, zone, phase in phase_timestamps:
        # Collect unique zones
        if not zones_visited or zones_visited[-1] != zone:
            zones_visited.append(zone)
        
        # Look for directional phase indicators
        phase_lower = phase.lower()
        if 'to_' in phase_lower:
            directional_indicators.append(phase_lower)
    
    # Analyze directional indicators first (most reliable)
    dhar_direction_score = 0
    dhule_direction_score = 0
    
    for direction_phase in directional_indicators:
        # Dhar to Dhule indicators
        if 'manawar_to_jhulwania' in direction_phase or 'jhulwania_to_maha' in direction_phase or 'maha_border_to_dhule' in direction_phase:
            dhar_direction_score += 2
        # Dhule to Dhar indicators  
        elif 'dhule_to_maha' in direction_phase or 'maha_border_to_jhulwania' in direction_phase or 'jhulwania_to_manawar' in direction_phase:
            dhule_direction_score += 2
    
    # If we have strong directional indicators, use them
    if dhar_direction_score > dhule_direction_score and dhar_direction_score > 0:
        # Debug logging
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"🧭 DIRECTION: dhar_to_dhule (directional score: {dhar_direction_score} vs {dhule_direction_score}, indicators: {directional_indicators})")
        return 'dhar_to_dhule'
    elif dhule_direction_score > dhar_direction_score and dhule_direction_score > 0:
        # Debug logging
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"🧭 DIRECTION: dhule_to_dhar (directional score: {dhule_direction_score} vs {dhar_direction_score}, indicators: {directional_indicators})")
        return 'dhule_to_dhar'
    
    # Fallback to zone sequence analysis
    dhar_to_dhule_order = ['manawar', 'jhulwania', 'maha_border', 'dhule']
    dhule_to_dhar_order = ['dhule', 'maha_border', 'jhulwania', 'manawar']
    
    def calculate_sequence_score(zones, expected_order):
        if not zones:
            return 0
        
        score = 0
        last_index = -1
        
        for zone in zones:
            if zone in expected_order:
                current_index = expected_order.index(zone)
                if current_index > last_index:
                    score += 1
                    last_index = current_index
                else:
                    # Less penalty for out-of-order (vehicles can backtrack)
                    score -= 0.2
        
        # Bonus for starting/ending at correct zones
        if zones and zones[0] == expected_order[0]:
            score += 1
        if zones and len(zones) > 1 and zones[-1] == expected_order[-1]:
            score += 1
        
        return score
    
    dhar_score = calculate_sequence_score(zones_visited, dhar_to_dhule_order)
    dhule_score = calculate_sequence_score(zones_visited, dhule_to_dhar_order)
    
    # Choose direction with higher score
    if dhar_score > dhule_score:
        # Debug logging
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"🧭 DIRECTION: dhar_to_dhule (zone sequence score: {dhar_score} vs {dhule_score}, zones: {zones_visited})")
        return 'dhar_to_dhule'
    elif dhule_score > dhar_score:
        # Debug logging
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"🧭 DIRECTION: dhule_to_dhar (zone sequence score: {dhule_score} vs {dhar_score}, zones: {zones_visited})")
        return 'dhule_to_dhar'
    
    # Final tie-breaker: use first and last zones with better logic
    if zones_visited:
        first = zones_visited[0]
        last = zones_visited[-1] if len(zones_visited) > 1 else first
        
        # Strong indicators for direction
        if first == 'manawar' and last == 'dhule':
            return 'dhar_to_dhule'
        elif first == 'dhule' and last == 'manawar':
            return 'dhule_to_dhar'
        # Weaker indicators
        elif first == 'manawar':
            return 'dhar_to_dhule'
        elif first == 'dhule':
            return 'dhule_to_dhar'
        elif last == 'dhule':
            return 'dhar_to_dhule'
        elif last == 'manawar':
            return 'dhule_to_dhar'
    
    return 'dhar_to_dhule'  # Default

def determine_direction_from_timeline(timeline):
    """
    Determine direction based on processed timeline phases.
    This analyzes the sequence of phases to detect route direction.
    """
    if not timeline:
        return None
    
    # Extract zone sequence from timeline phases
    zones_in_timeline = []
    directional_phases = []
    
    for entry in timeline:
        phase = entry.get('phase', '').lower()
        
        # Extract zone
        zone = _zone_from_phase(phase)
        if zone != 'unknown' and (not zones_in_timeline or zones_in_timeline[-1] != zone):
            zones_in_timeline.append(zone)
        
        # Look for directional indicators
        if 'to_' in phase:
            directional_phases.append(phase)
    
    # Analyze directional phases
    if directional_phases:
        dhule_to_dhar_indicators = 0
        dhar_to_dhule_indicators = 0
        
        for phase in directional_phases:
            if any(pattern in phase for pattern in ['dhule_to_', 'jhulwania_to_manawar', 'maha_border_to_jhulwania']):
                dhule_to_dhar_indicators += 1
            elif any(pattern in phase for pattern in ['manawar_to_', 'jhulwania_to_maha', 'maha_border_to_dhule']):
                dhar_to_dhule_indicators += 1
        
        if dhule_to_dhar_indicators > dhar_to_dhule_indicators:
            return 'dhule_to_dhar'
        elif dhar_to_dhule_indicators > dhule_to_dhar_indicators:
            return 'dhar_to_dhule'
    
    # Analyze zone sequence
    if len(zones_in_timeline) >= 2:
        first_zone = zones_in_timeline[0]
        last_zone = zones_in_timeline[-1]
        
        # Clear direction indicators
        if first_zone == 'dhule' and last_zone == 'manawar':
            return 'dhule_to_dhar'
        elif first_zone == 'manawar' and last_zone == 'dhule':
            return 'dhar_to_dhule'
        
        # Check for route patterns
        zone_sequence_str = ' -> '.join(zones_in_timeline)
        if 'dhule' in zone_sequence_str and 'manawar' in zone_sequence_str:
            dhule_pos = zone_sequence_str.find('dhule')
            manawar_pos = zone_sequence_str.find('manawar')
            
            if dhule_pos < manawar_pos:
                return 'dhule_to_dhar'
            elif manawar_pos < dhule_pos:
                return 'dhar_to_dhule'
    
    return None

def process_vehicle_journey(vehicle_data):
    vehicle_data.sort(key=lambda x: x['last_connected'])
    timeline = []
    prev_status = None
    prev_time = None
    for rec in vehicle_data:
        try:
            lat, lon = parse_gps_location(rec.get('gps_location') or '')
        except Exception:
            # skip malformed/empty gps points
            continue
        status = get_geofence_status(lat, lon, rec['vehicle_status'])
        try:
            time = datetime.fromisoformat(rec['last_connected'].replace('Z', '+00:00'))
        except Exception:
            # skip if timestamp can't be parsed
            continue
        if prev_status is not None and status != prev_status:
            timeline.append({
                'phase': prev_status,
                'start': prev_time.isoformat(),
                'end': time.isoformat(),
                'duration_seconds': int((time - prev_time).total_seconds())
            })
            prev_time = time
            prev_status = status
        elif prev_status is None:
            prev_status = status
            prev_time = time
    # Add last phase
    if prev_status is not None and prev_time is not None:
        try:
            end_time = datetime.fromisoformat(vehicle_data[-1]['last_connected'].replace('Z', '+00:00'))
            duration = int((end_time - prev_time).total_seconds())
        except Exception:
            end_time = vehicle_data[-1].get('last_connected')
            duration = None
        timeline.append({
            'phase': prev_status,
            'start': prev_time.isoformat(),
            'end': end_time.isoformat() if isinstance(end_time, datetime) else end_time,
            'duration_seconds': duration,
        })
    direction = determine_direction(vehicle_data)
    
    # Also try timeline-based direction detection for verification
    timeline_direction = determine_direction_from_timeline(timeline)
    
    # Use timeline direction if GPS direction is uncertain
    if direction == 'dhule_to_dhar' and timeline_direction and timeline_direction != direction:
        # Cross-validate with timeline analysis
        final_direction = timeline_direction
    else:
        final_direction = direction
    
    return {'direction': final_direction, 'timeline': timeline}

def _zone_from_phase(phase: str) -> str:
    # Normalize the phase down to a zone name
    if not phase:
        return 'unknown'
    phase = phase.lower()
    if 'manawar' in phase:
        return 'manawar'
    if 'jhulwania' in phase:
        return 'jhulwania'
    if 'dhule' in phase:
        return 'dhule'
    if 'maha' in phase or 'mahaborder' in phase or 'maha_border' in phase:
        return 'maha_border'
    return 'unknown'


def _label_transit_phases(timeline):
    # Replace generic 'transit' phase entries with descriptive labels
    # using the nearest surrounding non-transit zones.
    for i, entry in enumerate(timeline):
        if entry.get('phase') == 'transit':
            # find previous non-transit
            prev_zone = None
            for j in range(i - 1, -1, -1):
                p = timeline[j].get('phase')
                if p and p != 'transit':
                    prev_zone = _zone_from_phase(p)
                    break
            # find next non-transit
            next_zone = None
            for j in range(i + 1, len(timeline)):
                p = timeline[j].get('phase')
                if p and p != 'transit':
                    next_zone = _zone_from_phase(p)
                    break
            if prev_zone and next_zone and prev_zone != 'unknown' and next_zone != 'unknown':
                # Create properly formatted transit phase name that matches UI canonical order
                transit_phase = f"{prev_zone}_to_{next_zone}"
                entry['phase'] = transit_phase
                logger.info(f"Created transit phase: {transit_phase} (from {prev_zone} to {next_zone})")
            elif prev_zone and not next_zone:
                entry['phase'] = f"{prev_zone}_to_unknown"
                logger.info(f"Created incomplete transit: {prev_zone}_to_unknown")
            elif next_zone and not prev_zone:
                entry['phase'] = f"unknown_to_{next_zone}"
                logger.info(f"Created incomplete transit: unknown_to_{next_zone}")
            else:
                # Keep as 'transit' if we can't determine proper labeling
                entry['phase'] = 'transit'
                logger.info(f"Keeping generic transit (prev_zone={prev_zone}, next_zone={next_zone})")
    return timeline


def _format_hhmm(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    return f"{hours:02d}:{minutes:02d}"


def _cleanup_transit_same_zone(timeline):
    # Remove entries where a transit was labeled as X_to_X (same zone)
    cleaned = []
    for entry in timeline:
        phase = entry.get('phase', '')
        if isinstance(phase, str) and '_to_' in phase:
            parts = phase.split('_to_')
            if len(parts) == 2 and parts[0] == parts[1]:
                # skip same-zone transit
                continue
        cleaned.append(entry)
    return cleaned


def _remove_unknown_transits(timeline):
    # Remove entries where transit involves "unknown" zones
    cleaned = []
    for entry in timeline:
        phase = entry.get('phase', '')
        if isinstance(phase, str) and 'unknown' in phase.lower():
            # skip transits to/from unknown zones
            continue
        cleaned.append(entry)
    return cleaned


def _fill_missing_past_phases(timeline, vehicle_data, direction):
    """
    Fill missing past phases for incomplete current journeys using historical data.
    Only fills backward - not future phases. Time-respectful gap-filling WITH TIMESTAMPS.
    """
    import pytz
    from datetime import datetime, timedelta
    
    if not timeline or not direction:
        return timeline
    
    # Timezone setup
    ist_tz = pytz.timezone('Asia/Kolkata')
    current_date = datetime.now(ist_tz).date()
    
    # Get vehicle number for debugging
    vehicle_number = None
    if vehicle_data:
        vehicle_number = vehicle_data[0].get('truck_number', 'unknown')
    
    logger.info(f"Gap-fill: Processing {vehicle_number} - {len(timeline)} phases for direction {direction}")
    
    # Expected route sequences based on real system phases
    route_sequences = {
        'dhar_to_dhule': [
            'manawar_loading', 'manawar_to_jhulwania', 'jhulwania_yard', 
            'jhulwania_to_maha_border', 'maha_border', 'maha_border_to_dhule', 
            'dhule_yard', 'dhule_unloading'
        ],
        'dhule_to_dhar': [
            'dhule_unloading', 'dhule_to_maha_border', 'maha_border', 
            'maha_border_to_jhulwania', 'jhulwania_yard', 'jhulwania_to_manawar', 
            'manawar_yard', 'manawar_loading'
        ]
    }
    
    expected_sequence = route_sequences.get(direction, [])
    if not expected_sequence:
        return timeline
    
    # Find current live phase (most recent non-transit phase)
    current_live_phase = None
    current_live_time = None
    timeline_phases = set()
    first_phase_time = None
    
    for entry in timeline:
        phase = entry.get('phase', '')
        
        if phase and '_to_' not in phase:
            timeline_phases.add(phase)
            
            start_time_str = entry.get('start')
            if start_time_str:
                try:
                    start_time = datetime.fromisoformat(start_time_str.replace('Z', '+00:00')).astimezone(ist_tz)
                    
                    # Record first phase time for timestamp sequencing
                    if first_phase_time is None:
                        first_phase_time = start_time
                    
                    # Find the most recent phase (current live phase)
                    if current_live_phase is None or start_time > current_live_time:
                        current_live_phase = phase
                        current_live_time = start_time
                except Exception:
                    pass
    
    if not current_live_phase or current_live_phase not in expected_sequence:
        return timeline
    
    # Get position of current live phase
    current_position_idx = expected_sequence.index(current_live_phase)
    
    # Only look at PAST phases (before current position) - CRITICAL for time-respectful filling
    past_expected_phases = expected_sequence[:current_position_idx]
    
    # Find missing past phases
    missing_past_phases = [phase for phase in past_expected_phases if phase not in timeline_phases]
    
    if not missing_past_phases:
        logger.info(f"Gap-fill {vehicle_number}: No missing past phases for {current_live_phase}")
        return timeline
    
    logger.info(f"Gap-fill {vehicle_number}: Found {len(missing_past_phases)} missing past phases: {missing_past_phases}")
    
    # Collect historical data if available
    historical_phases = {}
    if vehicle_data:
        for record in vehicle_data:
            try:
                timestamp_str = record.get('last_connected', '')
                if timestamp_str:
                    timestamp = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00')).astimezone(ist_tz)
                    
                    # Use historical data from previous days OR any available data
                    gps_data = record.get('gps_location') or ''
                    vehicle_status = record.get('vehicle_status', '')
                    
                    if gps_data:
                        try:
                            lat, lon = parse_gps_location(gps_data)
                            if lat is not None and lon is not None:
                                geofence_status = get_geofence_status(lat, lon, vehicle_status)
                                
                                if geofence_status and geofence_status not in ['transit', 'unknown']:
                                    # Store all historical occurrences, preferring most recent
                                    if geofence_status not in historical_phases or timestamp > historical_phases[geofence_status]['time']:
                                        historical_phases[geofence_status] = {
                                            'time': timestamp,
                                            'vehicle': record.get('truck_number', '')
                                        }
                                    
                                    # Also check for loading-related statuses
                                    if 'LOADING' in vehicle_status.upper():
                                        loading_phase = 'manawar_loading'  # Default loading phase
                                        if loading_phase not in historical_phases or timestamp > historical_phases[loading_phase]['time']:
                                            historical_phases[loading_phase] = {
                                                'time': timestamp,
                                                'vehicle': record.get('truck_number', '')
                                            }
                                            logger.info(f"Gap-fill: Found LOADING status for {loading_phase} at {timestamp}")
                        except Exception:
                            continue
            except Exception:
                continue
    
    # Add missing past phases using historical data
    added_count = 0
    for missing_phase in missing_past_phases:
        hist_data = None
        hist_time = None
        
        # Try direct match first
        if missing_phase in historical_phases:
            hist_data = historical_phases[missing_phase]
            hist_time = hist_data['time']
        else:
            # Try phase mapping for substitutes - improved loading detection
            phase_mapping = {
                'manawar_loading': ['manawar_yard', 'manawar_charging', 'manawar_to_jhulwania'],
                'manawar_yard': ['manawar_charging', 'manawar_loading'],
                'jhulwania_yard': ['jhulwania_charging', 'jhulwania_to_maha_border'],
                'dhule_yard': ['dhule_charging', 'dhule_unloading', 'maha_border_to_dhule'],
                'dhule_unloading': ['dhule_yard', 'dhule_charging'],
                'maha_border': ['maha_border_to_dhule', 'maha_border_to_jhulwania', 'jhulwania_to_maha_border', 'dhule_to_maha_border'],
                # Transit phases can substitute for endpoints
                'manawar_to_jhulwania': ['manawar_loading', 'manawar_yard'],
                'jhulwania_to_maha_border': ['jhulwania_yard', 'jhulwania_charging'],
                'maha_border_to_dhule': ['maha_border', 'dhule_yard'],
                'dhule_to_maha_border': ['dhule_unloading', 'dhule_yard']
            }
            
            alternatives = phase_mapping.get(missing_phase, [])
            for alt_phase in alternatives:
                if alt_phase in historical_phases:
                    hist_data = historical_phases[alt_phase]
                    hist_time = hist_data['time']
                    break
        
        if hist_data and hist_time:
            # Keep actual historical timestamps showing when vehicle passed through
            end_time = hist_time + timedelta(minutes=30)
            
            # Format time display with date for yesterday's data
            time_display = hist_time.strftime('%Y-%m-%d %H:%M') if hist_time.date() < current_date else hist_time.strftime('%H:%M')
            end_time_display = end_time.strftime('%Y-%m-%d %H:%M') if end_time.date() < current_date else end_time.strftime('%H:%M')
            
            # Create gap-filled entry with actual timestamp
            gap_fill_entry = {
                'phase': missing_phase,
                'start': hist_time.isoformat(),
                'end': end_time.isoformat(),
                'duration_seconds': 1800,  # 30 minutes
                'duration_hhmm': '00:30',
                'status': 'completed_historical',
                'gap_filled': True,
                'historical': True,
                'time': time_display,
                'end_time': end_time_display
            }
            
            # Insert in correct position
            insert_index = 0
            phase_seq_idx = expected_sequence.index(missing_phase)
            
            for i, entry in enumerate(timeline):
                entry_phase = entry.get('phase', '')
                if entry_phase in expected_sequence:
                    entry_seq_idx = expected_sequence.index(entry_phase)
                    if entry_seq_idx > phase_seq_idx:
                        insert_index = i
                        break
                insert_index = i + 1
            
            timeline.insert(insert_index, gap_fill_entry)
            added_count += 1
            logger.info(f"Gap-fill {vehicle_number}: Added {missing_phase} at {hist_time}")
    
    # Add transit phases between consecutive phases
    if added_count > 0:
        added_count += _add_missing_transits(timeline)
    
    # Log what historical phases were available
    if not added_count and missing_past_phases:
        logger.warning(f"Gap-fill {vehicle_number}: Could not fill {missing_past_phases}. Available historical: {list(historical_phases.keys())}")
    
    logger.info(f"Gap-fill {vehicle_number}: Added {added_count} total phases")
    return timeline


def _add_missing_transits(timeline):
    """
    Add missing transit phases between zones after gap-filling.
    ALWAYS fill transit phases when both source and destination zones exist.
    """
    import pytz
    from datetime import datetime, timedelta
    
    ist_tz = pytz.timezone('Asia/Kolkata')
    added_count = 0
    
    # Sort timeline by start time
    timeline.sort(key=lambda x: x.get('start', ''))
    
    i = 0
    while i < len(timeline) - 1:
        current_phase = timeline[i].get('phase', '')
        next_phase = timeline[i + 1].get('phase', '')
        
        # Skip if either is already a transit phase
        if '_to_' in current_phase or '_to_' in next_phase:
            i += 1
            continue
            
        # Check if we need a transit phase
        current_zone = _zone_from_phase(current_phase)
        next_zone = _zone_from_phase(next_phase)
        
        if (current_zone != next_zone and 
            current_zone != 'unknown' and 
            next_zone != 'unknown'):
            
            transit_phase = f"{current_zone}_to_{next_zone}"
            
            try:
                current_end = timeline[i].get('end') or timeline[i].get('start')
                next_start = timeline[i + 1].get('start')
                
                if current_end and next_start:
                    current_time = datetime.fromisoformat(current_end.replace('Z', '+00:00')).astimezone(ist_tz)
                    next_time = datetime.fromisoformat(next_start.replace('Z', '+00:00')).astimezone(ist_tz)
                    
                    # ALWAYS create transit - even for small or negative gaps
                    time_diff = (next_time - current_time).total_seconds()
                    
                    if time_diff > 120:  # Gap > 2 minutes - use gap
                        transit_start = current_time + timedelta(minutes=1)
                        transit_end = next_time - timedelta(minutes=1)
                    elif time_diff > 0:  # Small positive gap
                        transit_start = current_time
                        transit_end = next_time
                    else:  # No gap or negative gap - create minimal transit
                        transit_start = current_time
                        transit_end = current_time + timedelta(minutes=30)  # Default 30 min
                    
                    # Ensure minimum duration
                    if (transit_end - transit_start).total_seconds() < 60:
                        transit_end = transit_start + timedelta(minutes=30)
                    
                    transit_entry = {
                        'phase': transit_phase,
                        'start': transit_start.isoformat(),
                        'end': transit_end.isoformat(),
                        'duration_seconds': int((transit_end - transit_start).total_seconds()),
                        'duration_hhmm': _format_hhmm(int((transit_end - transit_start).total_seconds())),
                        'status': 'completed_historical',  # Blue translucent styling
                        'gap_filled': True,
                        'transit_filled': True,
                        'time': transit_start.strftime('%H:%M'),
                        'end_time': transit_end.strftime('%H:%M')
                    }
                    
                    timeline.insert(i + 1, transit_entry)
                    added_count += 1
                    logger.info(f"Gap-fill: Added transit {transit_phase} (gap: {time_diff/60:.1f} min)")
                    
                    # Skip the inserted transit phase
                    i += 2
                    continue
                else:
                    # No timing data - create basic transit
                    transit_entry = {
                        'phase': transit_phase,
                        'start': current_end or 'Unknown',
                        'end': next_start or 'Unknown',
                        'duration_seconds': 1800,  # 30 minutes default
                        'duration_hhmm': '30:00',
                        'status': 'completed_historical',
                        'gap_filled': True,
                        'transit_filled': True,
                        'time': 'Unknown',
                        'end_time': 'Unknown'
                    }
                    
                    timeline.insert(i + 1, transit_entry)
                    added_count += 1
                    logger.info(f"Gap-fill: Added default transit {transit_phase}")
                    
                    # Skip the inserted transit phase
                    i += 2
                    continue
            except Exception as e:
                logger.warning(f"Error creating transit {transit_phase}: {e}")
                
        i += 1
    
    return added_count


def _fill_missing_transit_phases(timeline, expected_sequence, historical_phases):
    """
    Fill missing transit phases between zones (e.g., zone_A_to_zone_B)
    when there's a gap between end of zone A and start of zone B
    """
    import pytz
    from datetime import datetime, timedelta
    
    if len(timeline) < 2:
        return 0
        
    ist_tz = pytz.timezone('Asia/Kolkata')
    added_count = 0
    
    # Sort timeline by start time to ensure proper order
    timeline.sort(key=lambda x: x.get('start', ''))
    
    # Check gaps between consecutive phases
    i = 0
    while i < len(timeline) - 1:
        current_phase = timeline[i].get('phase', '')
        next_phase = timeline[i + 1].get('phase', '')
        
        # Skip if either is already a transit phase
        if '_to_' in current_phase or '_to_' in next_phase:
            i += 1
            continue
            
        # Check if there's a zone transition that needs a transit phase
        current_zone = _zone_from_phase(current_phase)
        next_zone = _zone_from_phase(next_phase)
        
        if current_zone != next_zone and current_zone != 'unknown' and next_zone != 'unknown':
            # We need a transit phase between these zones
            transit_phase = f"{current_zone}_to_{next_zone}"
            
            # Create transit phase based on timing between the two phases
            try:
                current_end = timeline[i].get('end') or timeline[i].get('start')
                next_start = timeline[i + 1].get('start')
                
                if current_end and next_start:
                    current_time = datetime.fromisoformat(current_end.replace('Z', '+00:00')).astimezone(ist_tz)
                    next_time = datetime.fromisoformat(next_start.replace('Z', '+00:00')).astimezone(ist_tz)
                    
                    # Create transit phase in the middle
                    transit_start = current_time + timedelta(minutes=1)
                    transit_end = next_time - timedelta(minutes=1)
                    
                    if transit_start < transit_end:
                        transit_entry = {
                            'phase': transit_phase,
                            'start': transit_start.isoformat(),
                            'end': transit_end.isoformat(),
                            'duration_seconds': int((transit_end - transit_start).total_seconds()),
                            'duration_hhmm': _format_hhmm(int((transit_end - transit_start).total_seconds())),
                            'status': 'completed_historical',  # Transit gap-fill
                            'gap_filled': True,
                            'transit_filled': True,
                            'time': transit_start.strftime('%H:%M'),
                            'end_time': transit_end.strftime('%H:%M')
                        }
                        
                        timeline.insert(i + 1, transit_entry)
                        added_count += 1
                        print(f"GAP-FILL DEBUG: Added transit phase {transit_phase} between {current_phase} and {next_phase}")
                        
                        # Skip the newly inserted phase
                        i += 2
                        continue
            except Exception as e:
                print(f"GAP-FILL DEBUG: Failed to create transit phase: {e}")
                
        i += 1
        
    return added_count


def make_timeline_for_all(data):
    # Group records by vehicle_no (fall back to vehicle_id if vehicle_no is missing)
    vehicles = {}
    for row in data:
        key = row.get('vehicle_no') or str(row.get('vehicle_id'))
        vehicles.setdefault(key, []).append(row)

    results = {}
    for key, vdata in vehicles.items():
        res = process_vehicle_journey(vdata)
        # post-process timeline to label transits by surrounding zones
        timeline = _label_transit_phases(res.get('timeline', []))
        # remove same-zone transits (e.g., manawar_to_manawar)
        timeline = _cleanup_transit_same_zone(timeline)
        # remove transits involving unknown zones
        timeline = _remove_unknown_transits(timeline)
        # Fill missing past phases using historical data
        timeline = _fill_missing_past_phases(timeline, vdata, res.get('direction'))
        # add hh:mm duration and display timestamps with dates
        for t in timeline:
            t['duration_hhmm'] = _format_hhmm(t.get('duration_seconds'))
            
            # Add formatted display timestamps with date for all phases
            try:
                from datetime import datetime
                import pytz
                ist_tz = pytz.timezone('Asia/Kolkata')
                current_date = datetime.now(ist_tz).date()
                
                # Format start time
                start_str = t.get('start')
                if start_str and isinstance(start_str, str):
                    start_dt = datetime.fromisoformat(start_str.replace('Z', '+00:00')).astimezone(ist_tz)
                    # Always include date and time
                    t['display_start'] = start_dt.strftime('%Y-%m-%d %H:%M')
                    # Also keep just time for backward compatibility
                    if 'time' not in t:
                        t['time'] = start_dt.strftime('%H:%M')
                
                # Format end time  
                end_str = t.get('end')
                if end_str and isinstance(end_str, str):
                    end_dt = datetime.fromisoformat(end_str.replace('Z', '+00:00')).astimezone(ist_tz)
                    # Always include date and time
                    t['display_end'] = end_dt.strftime('%Y-%m-%d %H:%M')
                    # Also keep just time for backward compatibility
                    if 'end_time' not in t:
                        t['end_time'] = end_dt.strftime('%H:%M')
            except Exception:
                pass  # If formatting fails, continue without display timestamps
                
        res['timeline'] = timeline
        results[key] = res
    return results


def main():
    parser = argparse.ArgumentParser(description='Build route timeline JSON for vehicles')
    parser.add_argument('--src', default=DEFAULT_SRC_URL, help='Source URL for vehicle data')
    parser.add_argument('--out', '-o', help='Write JSON results to this file (default: test_data/route_timeline.json)')
    args = parser.parse_args()

    try:
        data = fetch_vehicle_data(args.src)
    except Exception as exc:
        print(json.dumps({'error': str(exc)}))
        return 1
    
    results = make_timeline_for_all(data)
    
    # Default output to test_data folder if --out not provided
    output_path = args.out
    if not output_path:
        test_data_dir = os.path.join(os.path.dirname(__file__), 'test_data')
        os.makedirs(test_data_dir, exist_ok=True)
        output_path = os.path.join(test_data_dir, 'route_timeline.json')
    
    with open(output_path, 'w') as fh:
        json.dump(results, fh, indent=2, default=str)
    print(f'Wrote timeline to {output_path}')

if __name__ == "__main__":
    main()
