# MIS Trip Calculation System - Complete Technical Documentation

This document provides a comprehensive technical overview of the MIS (Management Information System) trip calculation engine used for electric vehicle fleet management. The system processes GPS telemetry data to automatically detect complete round trips following the pattern: **Manawar → Julwaniya → Dhule → [Shuttles] → Manawar**.

## Table of Contents

1. [System Overview](#system-overview)
2. [Architecture Components](#architecture-components)
3. [Data Models](#data-models)
4. [Geofence Configuration](#geofence-configuration)
5. [Core Processing Flow](#core-processing-flow)
6. [Service Layer Details](#service-layer-details)
7. [Trip Detection Logic](#trip-detection-logic)
8. [State Management](#state-management)
9. [Data Extraction Architecture](#data-extraction-architecture)
10. [Usage Examples](#usage-examples)
11. [Configuration Requirements](#configuration-requirements)

---

## System Overview

The MIS trip calculation system is designed to process continuous GPS telemetry streams from electric vehicles and automatically detect, validate, and calculate complete round-trip journeys. The system handles:

- **Multi-day trip processing** with state carry-over
- **Geofence-based location detection** using circles and polygons
- **Charging session identification** and energy calculations
- **Route validation** with shuttle stop support
- **Incremental processing** to handle large datasets efficiently
- **Fallback data sources** (intangles primary, iplt fallback)

### Key Business Logic

**Trip Pattern**: `Manawar (Loading/Charging) → Julwaniya (Intermediate) → Dhule (Delivery) → [Optional Shuttles] → Manawar (Return)`

**Log Date Anchoring**: Each trip's `log_date` is set to the date when the vehicle **exits Manawar** (departure date), not arrival date.

**State Persistence**: Incomplete trips are stored in `VehicleTripState` and carried forward across day boundaries to handle multi-day journeys.

---

## Architecture Components

```
┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│   Data Sources  │───▶│  Incremental     │───▶│  Trip Calculator│
│  (intangles/    │    │  Orchestrator    │    │  Service        │
│   iplt APIs)    │    │                  │    │                 │
└─────────────────┘    └──────────────────┘    └─────────────────┘
                                │                        │
                                ▼                        ▼
┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│ VehicleTripState│◀───│  State Manager   │───▶│  Geofence       │
│ (carry-over)    │    │                  │    │  Processor      │
└─────────────────┘    └──────────────────┘    └─────────────────┘
                                                        │
                                                        ▼
                              ┌──────────────────┐    ┌─────────────────┐
                              │ CalculatedTrip   │◀───│  Manual Entry   │
                              │ (final results)  │    │  Merger         │
                              └──────────────────┘    └─────────────────┘
```

---

## Data Models

### Core Models

#### `CalculatedTrip`
Stores complete trip calculations with all derived metrics.

**Key Fields:**
```python
vehicle_no = CharField(max_length=50)           # Vehicle registration
log_date = DateField()                          # Trip date (Manawar exit date)

# Manawar (Start/End)
manawar_in_time = DateTimeField()              # Entry to Manawar geofence
manawar_out_time = DateTimeField()             # Exit from Manawar geofence  
start_soc = DecimalField()                     # SOC when entering Manawar
closing_soc = DecimalField()                   # SOC after Manawar charging
trip_start_km = DecimalField()                 # Odometer at departure
trip_closed_km = DecimalField()                # Odometer at return

# Julwaniya (Intermediate)
julwaniya_entry_time = DateTimeField()         # Entry timestamp
julwaniya_exit_time = DateTimeField()          # Exit timestamp
julwaniya_charging_duration = CharField()      # HH:MM format
julwaniya_kwh = DecimalField()                 # Energy consumed during charging
closing_km_julwaniya = DecimalField()          # Odometer at Julwaniya
start_soc_julwaniya = DecimalField()           # SOC entering Julwaniya
end_soc_julwaniya = DecimalField()             # SOC exiting Julwaniya
closing_soc_julwaniya = DecimalField()         # SOC after Julwaniya charging

# Dhule (Delivery)
dhule_entry_time = DateTimeField()             # Entry timestamp
dhule_exit_time = DateTimeField()              # Exit timestamp  
dhule_charging_duration = CharField()          # HH:MM format
dhule_kwh = DecimalField()                     # Energy consumed
closing_km_dhule = DecimalField()              # Odometer at Dhule
start_soc_dhule = DecimalField()               # SOC entering Dhule
end_soc_dhule = DecimalField()                 # SOC exiting Dhule
closing_soc_dhule = DecimalField()             # SOC after Dhule charging

# Trip Totals & Timing
dhar_reach_time = DateTimeField()              # Return arrival at Manawar
total_distance_km = DecimalField()             # GPS-calculated distance
total_kwh = DecimalField()                     # Total energy consumed
vehicle_total_trip_time = CharField()          # Total trip duration (HH:MM)
efficiency_kwh_per_km = DecimalField()         # Energy efficiency

# Road Segments (travel between stops)
manawar_julwaniya_moving = CharField()         # HH:MM moving time  
manawar_julwaniya_stoppage = CharField()       # HH:MM stopped time
manawar_julwaniya_total = CharField()          # HH:MM total travel time
julwaniya_dhule_stoppage = CharField()         # HH:MM stopped time

# Metadata
calculated_at = DateTimeField(auto_now_add=True)
raw_data = TextField()                         # JSON blob of source intervals
```

#### `VehicleTripState`
Carries forward incomplete trip data across day boundaries.

```python
vehicle_no = CharField(max_length=50)
state_date = DateField()                       # As-of date for this state
accumulated_rows_json = TextField()            # JSON array of telemetry rows
last_cluster = CharField()                     # Last known location cluster
last_ts = DateTimeField()                     # Last telemetry timestamp  
rows_count = IntegerField()                   # Number of accumulated rows

# Unique constraint: (vehicle_no, state_date)
```

#### `DailyLog` 
Manual logistics entries that get merged with calculated trips.

```python
log_date = DateField()
horse_no = CharField()                        # Vehicle number (merge key)
driver_id = CharField()                       # Driver information
tonnage_load/tonnage_unload = DecimalField()  # Cargo weights
toll_paid_* = DecimalField()                  # Toll charges
maintenance = TextField()                     # Maintenance notes
# ... other logistics fields
```

---

## Geofence Configuration

### Location Definitions (`geofence_config.py`)

#### Circle Geofences
```python
CIRCLE_GEOFENCES = [
    # (name, latitude, longitude, radius_meters)
    ("Manawar Charging Point", 22.265524, 75.127794, 100),
    ("Manawar Tarpulien", 22.271049, 75.133974, 100), 
    ("Manawar Weighing Area", 22.269420, 75.133556, 100),
    ("Julwaniya General Area", 21.870419, 75.214469, 150),
    ("Dhule Gate", 21.156063, 74.853409, 100),
    ("Dhule unloading", 21.15111842, 74.84979354, 150),
]
```

#### Polygon Geofences  
```python
POLYGON_GEOFENCES = [
    # (name, [(lat, lon), ...])
    ("Manawar Loading Area", [
        [22.271683, 75.138225],
        [22.268312, 75.128871], 
        [22.262503, 75.128803],
        [22.262364, 75.139468],
    ]),
    ("Jhulwania Charging Point", [
        [21.870919, 75.214750],
        [21.870419, 75.213876],
        [21.869145, 75.214469], 
        [21.869929, 75.215546],
    ]),
    ("Charging Fence Dhule", [
        [21.150138, 74.850055],
        [21.148732, 74.849582],
        [21.149454, 74.847823],
        [21.150652, 74.848260],
    ]),
]
```

#### Cluster Mapping
```python
MANAWAR_FENCES = {
    "Manawar Out Area", "Manawar Tarpulien", "Manawar Charging Point",
    "Manawar Loading Area", "Manawar Weighing Area"
}

JULWANIYA_FENCES = {
    "Jhulwania Charging Point", "Julwaniya General Area"
}

DHULE_FENCES = {
    "Dhule Gate", "Dhule unloading", "Charging Fence Dhule"
}
```

### Constants
```python
BATTERY_CAPACITY_KWH = 282.0                  # Vehicle battery capacity
MAX_GAP_MINUTES = 120                         # Max telemetry gap before split
```

---

## Core Processing Flow

### 1. Data Ingestion (`data_source_client.py`)

```python
def fetch_telemetry_range(start_date, end_date, vehicle_no=None):
    """
    Fetch raw telemetry from centralized data_sources module.
    Routes through intangles (primary) with iplt fallback.
    
    Returns DataFrame with columns:
    - vehicle_no, vehicle_id, soc, battery_temp
    - gps_speed, gps_location, vehicle_status  
    - gps_time, last_connected, lat, lon
    - end_odometer (total vehicle distance)
    """
```

**Data Source Routing:**
1. **Primary**: intangles API via `https://voltrack-apis.transvolt.org/api/v1/telemetry`
2. **Fallback**: iplt API via separate `/location` + `/bms` endpoints
3. **Automatic failover** when intangles returns 0 records

### 2. Geofence Processing (`geofence_processor.py`)

#### Location Assignment
```python
def assign_geofence(lat, lon):
    """
    Assign geofence name based on coordinates.
    
    Priority Order:
    1. Polygon geofences (exact boundary check)
    2. Circle geofences (haversine distance ≤ radius)
    
    Returns: geofence_name or None
    """
```

#### Cluster Classification
```python  
def classify_cluster(geofence_name):
    """
    Map specific geofence to business cluster.
    
    Returns: "Manawar" / "Julwaniya" / "Dhule" / None
    """
```

#### Interval Building
```python
def build_intervals(df):
    """
    Convert point telemetry to time intervals.
    
    Process:
    1. Sort by vehicle_no, last_connected
    2. Shift to get next-point data  
    3. Calculate duration_s between consecutive points
    4. Filter: same vehicle, valid duration (≤ MAX_GAP_MINUTES)
    5. Mark charging intervals (soc_next > soc AND not moving)
    
    Returns DataFrame with columns:
    - vehicle_no, start_ts, end_ts, duration_s, status
    - geofence, cluster, lat, lon, lat_next, lon_next  
    - soc, soc_next, odometer, odometer_next, is_charging
    """
```

#### Cluster Visit Aggregation
```python
def build_cluster_visits(intervals_df):
    """
    Merge consecutive intervals in same cluster into visits.
    Handles geofence "flickering" where GPS briefly exits/re-enters.
    
    Returns List[Dict] with:
    - cluster: "Manawar"/"Julwaniya"/"Dhule"/None
    - start_idx, end_idx: interval slice boundaries
    - start_ts, end_ts: visit timestamps  
    """
```

### 3. Charging Detection

**Method**: SOC increase detection between intervals
```python
# Charging criteria:
soc_increasing = (
    intervals_df['soc'].notna() &
    intervals_df['soc_next'].notna() &  
    (intervals_df['soc'] > 0) &                    # Exclude sensor resets
    (intervals_df['soc_next'] > intervals_df['soc'])  # SOC must increase
)
not_moving = intervals_df['status'] != 'Moving'
intervals_df['is_charging'] = soc_increasing & not_moving
```

---

## Service Layer Details

### Incremental Trip Orchestrator (`incremental_trip_orchestrator.py`)

**Purpose**: Day-by-day processing with state carry-over for multi-day trips.

#### Main Processing Method
```python  
def process_date_range(start_date, end_date, vehicle_list, save_to_db=True):
    """
    Process date range incrementally with state management.
    
    For each day D in [start_date, end_date]:
        For each vehicle:
            1. Load VehicleTripState(vehicle, D-1) 
            2. Fetch telemetry for day D
            3. Merge accumulated + day D data (deduplicated)
            4. Run trip calculation on combined dataset
            5. Save completed trips to DB (if save_to_db=True)
            6. Determine carry-over data for day D+1
            7. Save VehicleTripState(vehicle, D)
    
    Returns: List[Dict] of all completed trips
    """
```

#### State Carry-Over Logic
```python
def _get_carry_over_rows(raw_df, completed_trips):
    """
    Determine which telemetry rows carry to next day.
    
    Logic Priority:
    1. If trips completed: keep rows from last trip's M2 (return Manawar) onwards
    2. Trim to last Manawar entry in remaining data (prevents unbounded growth)  
    3. If no Manawar found: keep all (vehicle mid-trip, data needed for closure)
    
    Returns: DataFrame of rows to carry forward
    """
```

### Trip Calculator Service (`trip_calculator_service.py`)

**Purpose**: Core trip detection and metric calculation logic.

#### Trip Pattern Validation
```python
def _calculate_trips_for_vehicle(vehicle_no, intervals_df):
    """
    Detect complete trips using flexible pattern matching.
    
    Required Pattern:
    - Phase 1: M → J → D (strict sequence)  
    - Phase 2: [J/D shuttles]* → M (flexible return with shuttles)
    
    Validation Rules:
    - Must start with Manawar
    - Forward: M→J→D must be consecutive 
    - Return: D→J and J→D shuttles allowed, any order
    - Must end with Manawar (trip closure)
    
    Returns: List[Dict] of complete trip metrics
    """
```

#### Trip Metrics Computation
```python  
def _compute_trip_metrics(vehicle_no, intervals_df, M1, J, D, M2, shuttle_visits):
    """
    Extract detailed metrics for a validated trip.
    
    Calculations:
    - Timestamps: entry/exit for each location
    - Charging: duration, kWh, SOC changes per location  
    - Distance: GPS haversine between consecutive points
    - Energy: SOC decreases during road segments only
    - Durations: moving vs stopped time per road segment
    
    Returns: Dict with 80+ calculated fields
    """
```

### Manual Entry Merger (`manual_entry_merger.py`)

**Purpose**: Merge calculated trips with manual logistics data.

#### Database Operations
```python
def save_calculated_trips(trips_list):
    """
    Bulk upsert calculated trips to CalculatedTrip table.
    
    Process:
    1. Convert string values to appropriate types (Decimal, DateTime)
    2. Upsert by (vehicle_no, manawar_in_time) - prevents duplicates
    3. Handle data type conversions and validation
    
    Returns: count of saved trips
    """

def merge_trips_with_logs(calculated_trips, start_date, end_date):
    """
    Merge calculated data with manual DailyLog entries.
    
    Matching Key: (normalized_vehicle_no, log_date)
    Priority: calculated_data overwrites manual_data 
    
    Returns: List[Dict] with merged trip+log data
    """
```

---

## Trip Detection Logic

### Pattern Recognition

#### Phase 1: Forward Journey Validation
```python
# Required sequence: Manawar → Julwaniya → Dhule
i = 0
while i < len(visits):
    if visits[i]["cluster"] != "Manawar":
        i += 1; continue
        
    j = i + 1
    if j >= len(visits) or visits[j]["cluster"] != "Julwaniya":
        i += 1; continue
        
    j += 1  
    if j >= len(visits) or visits[j]["cluster"] != "Dhule":
        i += 1; continue
        
    # Valid M→J→D found, proceed to Phase 2
```

#### Phase 2: Return Journey with Shuttles
```python
# Flexible return: [Dhule/Julwaniya shuttles]* → Manawar
last_location = "Dhule"
shuttle_indices = []

while j < len(visits):
    current = visits[j]["cluster"]
    
    if current == "Manawar":
        # Trip complete!
        break
    elif current == "Julwaniya" and last_location in ["Dhule", "Julwaniya"]:
        shuttle_indices.append(j); last_location = "Julwaniya"; j += 1
    elif current == "Dhule" and last_location in ["Dhule", "Julwaniya"]:  
        shuttle_indices.append(j); last_location = "Dhule"; j += 1
    else:
        # Invalid flow - break trip detection
        break
```

### Validation Rules

1. **Trip Minimum**: ≥ 4 cluster visits (M-J-D-M)
2. **Start Anchor**: Must begin with Manawar visit
3. **Forward Sequence**: M→J→D must be consecutive, no gaps
4. **Return Flexibility**: Supports D→J→D→J→...→M shuttle patterns  
5. **Flow Validation**: Can only move between adjacent valid locations
6. **Closure Requirement**: Must end with Manawar return

### Edge Cases Handled

- **Insufficient Visits**: < 4 visits logged with sequence 
- **Incomplete Trips**: Forward journey without return (carried in state)
- **Invalid Flow**: J→M direct (skipping D) → trip rejected
- **Geofence Flickering**: Brief exits/entries merged into continuous visits
- **Multi-day Trips**: State carried across day boundaries  
- **Charging vs Transit**: SOC increase = charging, decrease = energy consumption

---

## State Management

### VehicleTripState Lifecycle

#### State Creation
```python
# Day D processing:
prev_state = VehicleTripState.objects.filter(
    vehicle_no=vehicle_no,
    state_date=D - timedelta(days=1)
).first()
```

#### Data Accumulation 
```python
# Merge accumulated + fresh data:
if prev_state and prev_state.accumulated_rows_json:
    acc_records = json.loads(prev_state.accumulated_rows_json)
    acc_df = pd.DataFrame(acc_records)
    combined = pd.concat([acc_df, day_df]).drop_duplicates(['last_connected'])
```

#### State Persistence
```python
# Save carry-over for tomorrow:
VehicleTripState.objects.update_or_create(
    vehicle_no=vehicle_no,
    state_date=target_date,
    defaults={
        'accumulated_rows_json': carry_df.to_json(orient='records'),
        'last_cluster': last_cluster,
        'last_ts': last_timestamp, 
        'rows_count': len(carry_df)
    }
)
```

### Memory Management

- **Bounded Growth**: Only carry active trip data (from last Manawar entry)
- **Garbage Collection**: Triggered after every 50 vehicles in large fleets  
- **State Cleanup**: Remove stale states older than configured retention
- **Deduplication**: Remove duplicate telemetry points by timestamp

---

## Data Extraction Architecture

### Telemetry API Integration (`livetracker.data_sources`)

#### Primary Source: intangles
```python
# Endpoint: https://voltrack-apis.transvolt.org/api/v1/telemetry
# Headers: Authorization: Bearer {VOLTRACK_API_TOKEN}
# Params: start_date, end_date, vehicle_registration_number
```

#### Fallback Source: iplt  
```python
# Location API: {VOLTRACK_API_BASE_URL}/location  
# BMS API: {VOLTRACK_API_BASE_URL}/bms
# Merge strategy: nearest timestamp matching between location + BMS data
```

#### Automatic Failover Logic
```python
def _fetch_with_fallback(vehicle_reg):
    # Try intangles first
    points = fetch_intangles(vehicle_reg, start_date, end_date)
    if points:
        return points
        
    # Fall back to iplt
    logger.info(f"{vehicle_reg}: no intangles data, trying iplt fallback")
    points = fetch_iplt(vehicle_reg, start_date, end_date)
    if points:
        logger.info(f"{vehicle_reg}: {len(points)} points from iplt fallback")
    return points
```

---

## Usage Examples

### 1. Single Vehicle Processing
```python
from mis.services.incremental_trip_orchestrator import IncrementalTripOrchestrator
from datetime import date

orchestrator = IncrementalTripOrchestrator()
trips = orchestrator.process_date_range(
    start_date=date(2026, 1, 1),
    end_date=date(2026, 1, 31), 
    vehicle_list=['MH18BZ2647'],
    save_to_db=True
)
print(f"Found {len(trips)} completed trips")
```

### 2. Fleet Processing
```python  
from voltrack.vendor_config import KNOWN_FLEET

# Process entire fleet for date range
trips = orchestrator.process_date_range(
    start_date=date(2026, 3, 1),
    end_date=date(2026, 3, 31),
    vehicle_list=KNOWN_FLEET,  # 70 vehicles
    save_to_db=True
)
```

### 3. Trip Report Generation
```python
from mis.services.trip_report_orchestrator import TripReportOrchestrator

orchestrator = TripReportOrchestrator()

# Use cached data (fast)
excel_file = orchestrator.generate_report(
    start_date=date(2026, 3, 1),
    end_date=date(2026, 3, 31), 
    report_type='monthly',
    use_cached=True
)

# Force recalculation (slow)
excel_file = orchestrator.generate_report(
    start_date=date(2026, 3, 1),
    end_date=date(2026, 3, 31),
    report_type='monthly', 
    use_cached=False,
    save_to_db=True
)
```

### 4. Direct Trip Calculation
```python
from mis.services.trip_calculator_service import TripCalculator  
from mis.services.data_source_client import fetch_telemetry_range

calculator = TripCalculator()

# Fetch raw telemetry
telemetry_df = fetch_telemetry_range(
    start_date=date(2026, 3, 15),
    end_date=date(2026, 3, 15),
    vehicle_no='MH18BZ2647'
)

# Calculate trips
trips = calculator.calculate_trips(telemetry_df)
```

---

## Configuration Requirements

### Environment Variables  
```bash
# Primary telemetry API
VOLTRACK_API_TOKEN=your-api-token-here
VOLTRACK_API_BASE_URL=https://voltrack-apis.transvolt.org/api/v1

# Database (PostgreSQL)
DATABASE_URL=postgresql://user:pass@your-db-host:6432/voltrack_prod_db
```

### Fleet Configuration (`vendor_config.py`)
```python
KNOWN_FLEET = [
    'MH18BZ2647', 'MH18BZ2648', 'MH18BZ2649', 
    # ... 70 total vehicle registration numbers
    'MP09AR9487'
]
```

### Django Settings Integration
```python
# settings.py
INSTALLED_APPS = [
    'mis',           # Trip calculation app
    'livetracker',   # Data source integration
    # ...
]

# Logging configuration
LOGGING = {
    'loggers': {
        'mis.services': {'level': 'INFO'},
        'livetracker.data_sources': {'level': 'INFO'},
    }
}
```

### Database Tables Required
- `mis_calculated_trip` - Trip results storage
- `mis_vehicle_trip_state` - State carry-over  
- `mis_daily_log` - Manual logistics entries
- `mis_recompute_run` - Processing audit trail

---

## Performance Characteristics

### Processing Metrics
- **Single Vehicle-Day**: ~30-60 seconds (4000+ telemetry points)
- **Monthly Fleet (70 vehicles)**: ~8-12 hours (1.8M+ points)
- **Memory Usage**: ~200-500MB peak during large fleet processing
- **API Calls**: 1 call per vehicle per day (2,170 calls for 70v × 31d)

### Optimization Features  
- **Vectorized geofence detection** using numpy operations
- **Pandas interval building** with shift operations  
- **Bulk database operations** with upsert logic
- **Incremental state management** prevents data re-processing
- **Garbage collection** during long-running operations
- **Connection pooling** for database operations

### Scaling Considerations
- **Horizontal**: Process different date ranges in parallel
- **Vertical**: Optimize geofence algorithms for larger fleets
- **Caching**: VehicleTripState reduces redundant API calls  
- **Batch Size**: Configurable vehicle batch sizes for memory management

---

This documentation provides the complete technical foundation for implementing the MIS trip calculation system in other applications. The modular architecture allows individual components (geofence processing, trip detection, state management) to be integrated independently based on specific requirements.