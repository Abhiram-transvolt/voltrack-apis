# livetracker/views.py
from django.shortcuts import render
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import timedelta, datetime
from django.conf import settings
from django.core.cache import cache
import requests
import logging
import os
import time
import pandas as pd
from .analytics.analytics_service import format_analytics_response
from .analytics.charging_sessions import aggregate_charging_sessions, charging_sessions_to_dataframe
from .analytics.stoppage_sessions import aggregate_stoppage_sessions, stoppage_sessions_to_dataframe
from .analytics.dashboard_report import download_dashboard_report
@login_required
@require_http_methods(["GET"])
def dashboard_report_view(request):
    """
    Download Excel dashboard report for all vehicles (latest point per vehicle).
    """
    return download_dashboard_report(request)
from .models import VehicleAlert
from .alertService.telegram import send_telegram_message
from dashboard.models import Vehicle
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Simple in-memory cache for geocoding results to reduce API calls
GEOCODE_CACHE_TIMEOUT = 86400  # 24 hours in seconds (addresses don't change often)

# Rate limiting: Nominatim allows max 1 request per second
_last_nominatim_request_time = 0
_nominatim_rate_limit_lock = None

def _wait_for_rate_limit():
    """Ensure we don't exceed Nominatim's 1 request per second limit."""
    global _last_nominatim_request_time
    current_time = time.time()
    time_since_last_request = current_time - _last_nominatim_request_time
    
    if time_since_last_request < 1.0:
        sleep_time = 1.0 - time_since_last_request
        logger.debug(f"⏱️ Rate limiting: sleeping for {sleep_time:.2f}s")
        time.sleep(sleep_time)
    
    _last_nominatim_request_time = time.time()


@login_required
def all_view(request):
    # Returns the All Vehicles view (map with tails)
    return render(request, "livetracker/dashboard.html")


@login_required
def vehicle_view(request, registration_number):
    # Returns single-vehicle analytics + playback page
    return render(
        request,
        "livetracker/vehicle.html",
        {"registration_number": registration_number},
    )


@login_required
def vehicle_history_view(request, registration_number, date):
    """
    Returns historical vehicle analytics + playback page for a specific date.
    Uses the same template as live view but with historical data.
    """
    return render(
        request,
        "livetracker/vehicle_history.html",
        {
            "registration_number": registration_number,
            "historical_date": date,
        },
    )


@login_required
def logs_view(request):
    return render(request, "livetracker/logs.html")


def send_message_telegram(request):
    """
    Manual endpoint to send a custom message to Telegram.
    Expects a 'message' parameter in GET or POST.
    """
    message = request.GET.get("message") or request.POST.get("message")
    if not message:
        return JsonResponse(
            {"success": False, "error": "No message provided"}, status=400
        )

    try:
        result = send_telegram_message(message)
        return JsonResponse({"success": True, "result": result})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@login_required
@csrf_exempt
@require_http_methods(["GET"])
def vehicle_analytics_api(request, registration_number):
    """
    API endpoint to get analytics for a specific vehicle.
    Uses the analytics functions from the analytics module.
    Supports optional 'date' query parameter for historical data.
    """

    domain = settings.SMARTFASTAPI_DOMAIN
    historical_date = request.GET.get('date')  # Optional date parameter
    
    # Set up headers with API key
    headers = {}
    if hasattr(settings, 'SMARTFASTAPI_ACCESS_KEY') and settings.SMARTFASTAPI_ACCESS_KEY:
        headers['x-api-key'] = settings.SMARTFASTAPI_ACCESS_KEY
    
    try:
        # Fetch vehicle data from the unified API endpoint
        api_url = f"{domain}/vehicleiplt"
        params = {"vehicle_no": registration_number}
        
        if historical_date:
            # Add date parameter for historical data
            params["date"] = historical_date
            logger.info(f"Fetching historical analytics data from: {api_url} with params: {params}")
        else:
            logger.info(f"Fetching analytics data from: {api_url} with params: {params}")
        
        response = requests.get(api_url, params=params, headers=headers, timeout=10)

        if response.status_code != 200:
            logger.error(
                f"API returned status {response.status_code} for vehicle {registration_number}"
            )
            return JsonResponse(
                {"error": f"Failed to fetch vehicle data: {response.status_code}"},
                status=400,
            )

        vehicle_data = response.json()
        logger.info(
            f"Received {len(vehicle_data) if isinstance(vehicle_data, list) else 0} data points for {registration_number}"
        )

        if not isinstance(vehicle_data, list):
            logger.error(
                f"Invalid data format: expected list, got {type(vehicle_data).__name__}"
            )
            return JsonResponse(
                {"error": "Invalid data format received from API"}, status=400
            )

        if len(vehicle_data) == 0:
            logger.warning(f"No data available for vehicle {registration_number}")
            return JsonResponse(
                {"error": "No data available for this vehicle"}, status=404
            )

        # Use the analytics service to format the response
        analytics = format_analytics_response(vehicle_data, registration_number)
        # print("Final analytics response:", analytics["soc_time_series"])  #check here
        logger.info(f"Analytics calculated successfully for {registration_number}")

        return JsonResponse(analytics)

    except requests.RequestException as e:
        logger.error(f"API request failed for {registration_number}: {str(e)}")
        return JsonResponse({"error": f"API request failed: {str(e)}"}, status=500)
    except Exception as e:
        logger.exception(f"Analytics calculation failed for {registration_number}")
        return JsonResponse(
            {"error": f"Analytics calculation failed: {str(e)}"}, status=500
        )


@csrf_exempt
@login_required
@require_http_methods(["GET"])
def get_recent_alerts(request):
    """
    API endpoint to fetch recent alerts (last 5 minutes by default).
    Used for polling and displaying alerts in the frontend.
    """
    try:
        # Get time range from query params (default: last 5 minutes)
        minutes = int(request.GET.get("minutes", 5))
        time_threshold = timezone.now() - timedelta(minutes=minutes)

        # Fetch recent alerts
        recent_alerts = VehicleAlert.objects.filter(
            created_at__gte=time_threshold
        ).order_by("-created_at")[
            :50
        ]  # Limit to last 50 alerts

        # Convert to list of dicts
        alerts_data = []
        for alert in recent_alerts:
            alerts_data.append(
                {
                    "id": alert.id,
                    "vehicle_id": alert.vehicle_id,
                    "vehicle_no": alert.vehicle_no,
                    "driver_name": alert.driver_name,
                    "geofence_name": alert.geofence_name,
                    "gps_location": alert.gps_location,
                    "lat": alert.lat,
                    "lon": alert.lon,
                    "soc": alert.soc,
                    "alert_type": alert.alert_type,
                    "text": alert.text,
                    "created_at": (
                        alert.created_at.isoformat() if alert.created_at else None
                    ),
                }
            )

        return JsonResponse(
            {"success": True, "count": len(alerts_data), "alerts": alerts_data}
        )

    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@csrf_exempt
@login_required
@require_http_methods(["POST"])
def mark_alert_seen(request, alert_id):
    """
    Mark an alert as seen/acknowledged.
    """
    try:
        alert = VehicleAlert.objects.get(id=alert_id)
        # You can add a 'seen' field to the model if needed
        return JsonResponse(
            {"success": True, "message": f"Alert {alert_id} marked as seen"}
        )
    except VehicleAlert.DoesNotExist:
        return JsonResponse({"success": False, "error": "Alert not found"}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@login_required
@require_http_methods(["GET"])
def reverse_geocode(request):
    """
    Proxy endpoint for reverse geocoding using Nominatim.
    Solves CORS issues and provides proper User-Agent header.
    Includes caching to reduce API calls and improve response times.
    
    Usage: GET /livetracker/api/geocode/?lat=21.43014&lon=74.98326
    """
    try:
        lat = request.GET.get('lat')
        lon = request.GET.get('lon')
        
        if not lat or not lon:
            return JsonResponse(
                {"success": False, "error": "Missing lat or lon parameters"}, 
                status=400
            )
        
        # Validate coordinates
        try:
            lat_float = float(lat)
            lon_float = float(lon)
            
            if lat_float < -90 or lat_float > 90:
                return JsonResponse(
                    {"success": False, "error": "Latitude must be between -90 and 90"}, 
                    status=400
                )
            
            if lon_float < -180 or lon_float > 180:
                return JsonResponse(
                    {"success": False, "error": "Longitude must be between -180 and 180"}, 
                    status=400
                )
                
        except ValueError:
            return JsonResponse(
                {"success": False, "error": "Invalid coordinate format"}, 
                status=400
            )
        
        # Round coordinates to 4 decimal places for cache key (~11 meters precision)
        # This helps reduce unique API calls for nearby coordinates
        cache_lat = round(lat_float, 4)
        cache_lon = round(lon_float, 4)
        cache_key = f"geocode_{cache_lat}_{cache_lon}"
        
        # Check cache first
        cached_result = cache.get(cache_key)
        if cached_result:
            # logger.info(f"✅ Geocoding cache hit: lat={lat_float}, lon={lon_float}")
            return JsonResponse(cached_result)
        
        # Make request to Nominatim with proper headers
        nominatim_url = f"https://nominatim.openstreetmap.org/reverse"
        params = {
            'format': 'json',
            'lat': lat_float,
            'lon': lon_float,
            'zoom': 18,
            'addressdetails': 1
        }
        
        # Nominatim requires a User-Agent header as per their usage policy
        headers = {
            'Accept': 'application/json',
            'User-Agent': 'Voltrack'
        }
        
        # logger.info(f"🌐 Geocoding request: lat={lat_float}, lon={lon_float}")
        
        # Respect Nominatim's rate limit (1 request per second)
        _wait_for_rate_limit()
        
        # Make request with timeout (increased to 15 seconds)
        # Also add retry logic with exponential backoff
        max_retries = 2
        retry_delay = 1  # seconds
        
        for attempt in range(max_retries + 1):
            try:
                response = requests.get(
                    nominatim_url, 
                    params=params, 
                    headers=headers,
                    timeout=15  # Increased from 10 to 15 seconds
                )
                break  # Success, exit retry loop
            except requests.exceptions.Timeout:
                if attempt < max_retries:
                    # logger.warning(f"⚠️ Geocoding timeout (attempt {attempt + 1}/{max_retries + 1}), retrying in {retry_delay}s...")
                    time.sleep(retry_delay)
                    retry_delay *= 2  # Exponential backoff
                    continue
                else:
                    raise  # Re-raise on final attempt
        
        if response.status_code == 200:
            data = response.json()
            
            # Check for API error
            if 'error' in data:
                logger.warning(f"⚠️ Nominatim error: {data['error']}")
                return JsonResponse(
                    {"success": False, "error": data['error']}, 
                    status=400
                )
            
            # Return formatted address
            address = data.get('display_name', 'Address unavailable')
            logger.info(f"✅ Geocoding success: {address[:50]}...")
            
            result = {
                "success": True,
                "address": address,
                "full_data": data
            }
            
            # Cache the successful result
            cache.set(cache_key, result, GEOCODE_CACHE_TIMEOUT)
            
            return JsonResponse(result)
            
        elif response.status_code == 403:
            logger.error(f"❌ Nominatim 403 Forbidden - Rate limit or blocked")
            # Return fallback with coordinates instead of error
            return JsonResponse(
                {"success": True, "address": f"{lat}, {lon}", "fallback": True}, 
                status=200
            )
            
        elif response.status_code == 429:
            logger.error(f"❌ Nominatim 429 Too Many Requests")
            # Return fallback with coordinates instead of error
            return JsonResponse(
                {"success": True, "address": f"{lat}, {lon}", "fallback": True}, 
                status=200
            )
            
        else:
            logger.error(f"❌ Nominatim error: {response.status_code}")
            # Return fallback with coordinates instead of error
            return JsonResponse(
                {"success": True, "address": f"{lat}, {lon}", "fallback": True}, 
                status=200
            )
        
    except requests.exceptions.Timeout:
        logger.error("❌ Geocoding timeout")
        # Return fallback with coordinates
        return JsonResponse(
            {"success": True, "address": f"{lat}, {lon}", "fallback": True}, 
            status=200
        )
        
    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Geocoding request error: {str(e)}")
        # Return fallback with coordinates instead of error
        return JsonResponse(
            {"success": True, "address": f"{lat}, {lon}", "fallback": True}, 
            status=200
        )
        
    except Exception as e:
        logger.error(f"❌ Geocoding error: {str(e)}")
        # Return fallback with coordinates
        return JsonResponse(
             {"success": True, "address": f"{lat}, {lon}", "fallback": True}, 
            status=200
        )


@login_required
@require_http_methods(["POST"])
@csrf_exempt
def get_drivers_bulk(request):
    """
    BULK API endpoint to get driver details for multiple vehicles in one call.
    Replaces slow individual API calls with fast batch lookup.
    
    Usage: POST /livetracker/api/drivers/bulk/
    Body: {"registration_numbers": ["TN01AB1234", "TN01CD5678", ...]}
    
    Returns: {
        "TN01AB1234": {"driver_name": "John Doe", "driver_phone": "9876543210", "has_driver": true},
        "TN01CD5678": {"driver_name": "N/A", "driver_phone": "N/A", "has_driver": false},
        ...
    }
    """
    try:
        import json
        from roster.services.driverService import get_all_drivers_bulk
        
        # Parse request body
        body = json.loads(request.body)
        registration_numbers = body.get('registration_numbers', [])
        
        if not registration_numbers:
            return JsonResponse({'error': 'No registration numbers provided'}, status=400)
        
        # Use bulk service function (cached and optimized)
        drivers_data = get_all_drivers_bulk(registration_numbers)
        
        return JsonResponse(drivers_data)
        
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    except Exception as e:
        logger.error(f"Error in bulk driver fetch: {str(e)}", exc_info=True)
        return JsonResponse({'error': 'Service error'}, status=500)


def process_telemetry_to_timeline(multi_day_data):
    """
    Process multi-day telemetry data into timeline format for the UI
    Uses multi-day data for robust direction calculation but only shows today's phases in timeline
    
    Args:
        multi_day_data: Dict with vehicle_no as key and dict containing all_data, today_data, yesterday_data
        
    Returns:
        Dict: Timeline data in the format expected by the UI
    """
    try:
        # Import route_timeline processing function
        from .route_timeline import process_vehicle_journey
        
        timeline_data = {}
        today = datetime.now().strftime("%Y-%m-%d")
        
        for vehicle_no, vehicle_datasets in multi_day_data.items():
            if not vehicle_datasets or not vehicle_datasets.get('all_data'):
                continue
                
            try:
                # Use ALL data (yesterday + today) for direction calculation
                all_telemetry = vehicle_datasets['all_data']
                today_telemetry = vehicle_datasets['today_data']
                
                if not all_telemetry:
                    continue
                
                # Process with all data to get robust direction
                vehicle_timeline = process_vehicle_journey(all_telemetry)
                
                if vehicle_timeline:
                    # Keep the direction from multi-day analysis but filter timeline to today only
                    direction = vehicle_timeline.get('direction')
                    full_timeline = vehicle_timeline.get('timeline', [])
                    
                    # Post-process timeline
                    try:
                        from .route_timeline import _label_transit_phases, _cleanup_transit_same_zone, _remove_unknown_transits, _fill_missing_past_phases, _format_hhmm
                        full_timeline = _label_transit_phases(full_timeline)
                        full_timeline = _cleanup_transit_same_zone(full_timeline)
                        full_timeline = _remove_unknown_transits(full_timeline)
                        full_timeline = _fill_missing_past_phases(full_timeline, all_telemetry, direction)
                        
                        # Add formatted display timestamps and duration for all phases
                        import pytz
                        ist_tz = pytz.timezone('Asia/Kolkata')
                        
                        for t in full_timeline:
                            # Add duration in HH:MM format
                            try:
                                t['duration_hhmm'] = _format_hhmm(t.get('duration_seconds'))
                            except Exception:
                                t['duration_hhmm'] = None
                            
                            # Add formatted display timestamps with date for all phases
                            try:
                                # Format start time
                                start_str = t.get('start')
                                if start_str and isinstance(start_str, str):
                                    start_dt = datetime.fromisoformat(start_str.replace('Z', '+00:00')).astimezone(ist_tz)
                                    t['display_start'] = start_dt.strftime('%Y-%m-%d %H:%M')
                                    if 'time' not in t:
                                        t['time'] = start_dt.strftime('%H:%M')
                                
                                # Format end time  
                                end_str = t.get('end')
                                if end_str and isinstance(end_str, str):
                                    end_dt = datetime.fromisoformat(end_str.replace('Z', '+00:00')).astimezone(ist_tz)
                                    t['display_end'] = end_dt.strftime('%Y-%m-%d %H:%M')
                                    if 'end_time' not in t:
                                        t['end_time'] = end_dt.strftime('%H:%M')
                            except Exception as e:
                                logger.debug(f"Error formatting timestamps for phase: {e}")
                                pass
                    except Exception as e:
                        logger.error(f"Error in timeline post-processing: {e}")
                    
                    # Create timeline data with complete journey (all phases)
                    timeline_data[vehicle_no] = {
                        'direction': direction,
                        'timeline': full_timeline,
                        'vehicle_no': vehicle_no
                    }
                    
            except Exception as e:
                logger.error(f"Error processing timeline for {vehicle_no}: {e}")
                continue
        
        return timeline_data
        
    except Exception as e:
        logger.error(f"Error in process_telemetry_to_timeline: {e}")
        return {}


def fetch_day(vehicle_no, start_date, end_date):
    """Fetch vehicle data for a date range using the API"""
    load_dotenv()
    API_DOMAIN = os.getenv("SMARTFASTAPI_DOMAIN", "http://127.0.0.1:9082")  # Default to test server
    API_KEY = os.getenv("SMARTFASTAPI_ACCESS_KEY")
    
    url = f"{API_DOMAIN}/vehicleiplt/range"
    params = {"start_date": start_date, "end_date": end_date}
    
    # Only add vehicle_no if it's provided (for all vehicles, omit this parameter)
    if vehicle_no:
        params["vehicle_no"] = vehicle_no
    
    headers = {}
    if API_KEY:
        headers["x-api-key"] = API_KEY
    
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=60)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logger.error(f"Error fetching data for {vehicle_no} from {start_date} to {end_date}: {e}")
        return None


def fetch_all_vehicles_from_api():
    """Fetch ALL vehicle data from API for the last 2 days"""
    today = datetime.now().strftime("%Y-%m-%d")
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    
    logger.info(f"Fetching all vehicles data from API for {yesterday} to {today}")
    
    # Fetch data for ALL vehicles (don't specify vehicle_no parameter)
    all_data = fetch_day(None, yesterday, today)  # None means fetch all vehicles
    
    if all_data and isinstance(all_data, list):
        logger.info(f"Successfully fetched {len(all_data)} records from API")
        return all_data
    else:
        logger.warning("No data received from API")
        return []


def auto_sync_vehicles_from_api(api_data):
    """Automatically sync vehicles from API data to database"""
    if not api_data:
        return 0
    
    # Extract unique vehicle numbers from API data
    api_vehicles = set()
    for record in api_data:
        vehicle_no = record.get('vehicle_no')
        if vehicle_no:
            api_vehicles.add(vehicle_no)
    
    logger.info(f"Found {len(api_vehicles)} unique vehicles in API data")
    
    # Get existing vehicles from database
    existing_vehicles = set(Vehicle.objects.values_list('registration_number', flat=True))
    
    # Find vehicles that need to be added
    missing_vehicles = api_vehicles - existing_vehicles
    
    if not missing_vehicles:
        logger.info("All vehicles from API are already in database")
        return 0
    
    logger.info(f"Auto-syncing {len(missing_vehicles)} new vehicles to database")
    
    # Get default model type for new vehicles
    try:
        from dashboard.models import ModelType
        default_model_type = ModelType.objects.first()
        if not default_model_type:
            logger.error("No ModelType found in database. Cannot create new vehicles.")
            return 0
    except Exception as e:
        logger.error(f"Error getting ModelType: {e}")
        return 0
    
    # Create new vehicle records
    new_vehicles = []
    for vehicle_no in missing_vehicles:
        new_vehicles.append(
            Vehicle(
                registration_number=vehicle_no,
                model=default_model_type
            )
        )
    
    try:
        # Bulk create new vehicles
        created_vehicles = Vehicle.objects.bulk_create(new_vehicles, ignore_conflicts=True)
        logger.info(f"Successfully auto-synced {len(created_vehicles)} new vehicles: {', '.join(missing_vehicles)}")
        return len(created_vehicles)
    except Exception as e:
        logger.error(f"Error creating new vehicles: {e}")
        return 0


def process_api_data_to_timeline(api_data, vehicle_numbers):
    """Process raw API data directly to timeline format"""
    if not api_data:
        return {}
    
    # Organize API data by vehicle
    vehicles_data = {}
    for record in api_data:
        vehicle_no = record.get('vehicle_no')
        if vehicle_no in vehicle_numbers:  # Only process vehicles in our database
            if vehicle_no not in vehicles_data:
                vehicles_data[vehicle_no] = []
            vehicles_data[vehicle_no].append(record)
    
    # Sort data by timestamp for each vehicle
    for vehicle_no in vehicles_data:
        vehicles_data[vehicle_no] = sorted(
            vehicles_data[vehicle_no], 
            key=lambda x: x.get('last_connected', '')
        )
    
    # Convert to the same format as multi_day_data for timeline processing
    multi_day_format = {}
    today = datetime.now().strftime("%Y-%m-%d")
    
    for vehicle_no, records in vehicles_data.items():
        today_data = [r for r in records if r.get('last_connected', '').startswith(today)]
        
        multi_day_format[vehicle_no] = {
            'all_data': records,
            'today_data': today_data,
            'yesterday_data': [r for r in records if not r.get('last_connected', '').startswith(today)]
        }
    
    # Process using existing timeline processing function
    return process_telemetry_to_timeline(multi_day_format)

def get_multi_day_data(vehicle_numbers, days_back=1):
    """Fetch data for multiple days for all vehicles to get complete trip data"""
    today = datetime.now().strftime("%Y-%m-%d")
    yesterday = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    
    multi_day_data = {}
    for vehicle_no in vehicle_numbers:
        # Fetch data for the date range (yesterday to today)
        range_data = fetch_day(vehicle_no, yesterday, today)
        if range_data and isinstance(range_data, list):
            # Sort by timestamp (using last_connected field)
            sorted_data = sorted(range_data, key=lambda x: x.get('last_connected', ''))
            
            # Separate data by date for processing
            today_data = []
            yesterday_data = []
            
            for point in sorted_data:
                timestamp = point.get('last_connected', '')
                if timestamp.startswith(today):
                    today_data.append(point)
                elif timestamp.startswith(yesterday):
                    yesterday_data.append(point)
            
            # Store both datasets - all data for direction, today for display
            multi_day_data[vehicle_no] = {
                'all_data': sorted_data,  # For direction calculation
                'today_data': today_data,  # For timeline display
                'yesterday_data': yesterday_data  # For context if needed
            }
        else:
            multi_day_data[vehicle_no] = {
                'all_data': [],
                'today_data': [],
                'yesterday_data': []
            }
    
    return multi_day_data

@login_required
def timeline_table_view(request):
    """
    Route Timeline Table View - Shows checkpoint status for all trucks.
    
    This view displays a table with vehicle numbers and their route timeline status.
    Each truck has checkpoints that are color-coded (green=on-time, red=delayed).
    
    Trucks are automatically sorted by delay in descending order (highest delay first).
    
    Routes:
    - Dhar to Dhule: Yard → Charging → Loading → Jhulwania Charging → Maharashtra Border → Yard → Charging → Unloading
    - Dhule to Dhar: Yard → Charging → Loading → Maharashtra Border → Jhulwania Charging → Yard → Charging → Unloading
    
    Data source: Real-time multi-day API data with automatic vehicle sync
    """
    
    import json
    import os
    
    # Check if specific vehicle is requested
    requested_vehicle = request.GET.get('vehicleNumber') or request.GET.get('vehicle')
    
    # Always use real-time API data with multi-day fetching
    timeline_data = {}
    
    try:
        # Step 1: Fetch ALL vehicle data from API to discover new vehicles
        logger.info("Fetching all vehicle data from API to sync vehicles")
        all_api_data = fetch_all_vehicles_from_api()
        
        # Step 2: Auto-sync vehicles from API to database
        synced_vehicles = auto_sync_vehicles_from_api(all_api_data)
        
        # Step 3: Get updated vehicle list from database
        vehicles = Vehicle.objects.all().values_list('registration_number', flat=True)
        vehicle_numbers = list(vehicles)
        
        # Filter to specific vehicle if requested
        if requested_vehicle:
            if requested_vehicle in vehicle_numbers:
                vehicle_numbers = [requested_vehicle]
                logger.info(f"Filtering timeline data for specific vehicle: {requested_vehicle}")
            else:
                logger.warning(f"Requested vehicle {requested_vehicle} not found in database")
                vehicle_numbers = []
        
        if not vehicle_numbers:
            logger.warning("No vehicles found even after API sync")
            timeline_data = {}
        else:
            logger.info(f"Processing timeline data for {len(vehicle_numbers)} vehicles (including {synced_vehicles} newly synced)")
            
            # Step 4: Process the API data we already fetched to create timeline data
            timeline_data = process_api_data_to_timeline(all_api_data, vehicle_numbers)
            
            logger.info(f"Successfully processed timeline data for {len(timeline_data)} vehicles")
        
    except Exception as e:
        logger.error(f"Error fetching real-time data: {e}")
        # Fallback to empty timeline data if API fails
        timeline_data = {}
        
        # Try to get existing vehicles as backup
        try:
            vehicles = Vehicle.objects.all().values_list('registration_number', flat=True)
            vehicle_numbers = list(vehicles)
            logger.info(f"API failed, showing empty timeline for {len(vehicle_numbers)} existing vehicles")
            # Create empty timeline entries for existing vehicles
            for vehicle_no in vehicle_numbers:
                timeline_data[vehicle_no] = {
                    'checkpoints': [],
                    'total_delay': 0,
                    'status': 'No Data Available'
                }
        except Exception as fallback_error:
            logger.error(f"Fallback also failed: {fallback_error}")
            # Final fallback to mock data
            timeline_path = os.path.join(os.path.dirname(__file__), 'test_data', 'route_timeline.json')
            try:
                if os.path.exists(timeline_path):
                    with open(timeline_path) as f:
                        timeline_data = json.load(f)
                    logger.info(f"Final fallback to mock data with {len(timeline_data)} vehicles")
                    
                    # Debug: Check for historical flags
                    historical_count = 0
                    for vehicle_key, vehicle_data in timeline_data.items():
                        timeline = vehicle_data.get('timeline', [])
                        for phase in timeline:
                            if phase.get('historical', False):
                                historical_count += 1
                    print(f"VIEWS DEBUG: Found {historical_count} historical phases in JSON data")
                    logger.info(f"DEBUG: Found {historical_count} historical phases in JSON data")
                else:
                    timeline_data = {}
                    logger.warning("No mock data available, showing empty timeline")
            except Exception as mock_error:
                logger.error(f"Error loading fallback mock data: {mock_error}")
                timeline_data = {}

    def map_timeline_to_truck(vehicle_number, entry):
        # Map the timeline JSON entry to the format expected by the template
        from .alertService import alert_constants as ac

        PHASE_SLA = {
            'manawar_loading': ac.LOADING_DWELL_SECONDS,
            'dhule_unloading': ac.UNLOADING_DWELL_SECONDS,
            'manawar_charging': ac.CHARGING_OVER_SECONDS,
            'dhule_charging': ac.CHARGING_OVER_SECONDS,
            'jhulwania_charging': ac.CHARGING_OVER_SECONDS,
            'maha_border': ac.MAHA_BORDER_DWELL_SECONDS,
            # Transit phases - using correct phase keys from timeline data
            'manawar_to_jhulwania': ac.MANAWAR_TO_JHULWANIA_TARGET,
            'jhulwania_to_manawar': ac.MANAWAR_TO_JHULWANIA_TARGET,
            'jhulwania_to_maha_border': ac.JHULWANIA_TO_DHULE_TARGET,
            'maha_border_to_dhule': ac.JHULWANIA_TO_DHULE_TARGET,
            'dhule_to_maha_border': ac.JHULWANIA_TO_DHULE_TARGET,
            'maha_border_to_jhulwania': ac.JHULWANIA_TO_DHULE_TARGET,
            'manawar_yard': 0,
            'jhulwania_yard': 0,
            'dhule_yard': 0,
        }

        # UI box order and friendly names for each direction
        # Explicit mapping tables for each direction
        dhar_to_dhule_map = {
            'manawar_yard':      ('manawar_yard', 'Manawar Yard'),
            'manawar_loading':   ('manawar_loading', 'Loading'),
            'manawar_charging':  ('manawar_charging', 'Charging'),
            'manawar_to_jhulwania': ('manawar_to_jhulwania', 'Manawar to Jhulwania'),
            'jhulwania_yard':    ('jhulwania_yard', 'Jhulwania Yard'),
            'jhulwania_charging':('jhulwania_charging', 'Jhulwania Charging'),
            'jhulwania_to_maha_border': ('jhulwania_to_maha_border', 'Jhulwania to MH Border'),
            'maha_border':       ('maha_border', 'MH Border'),
            'maha_border_to_dhule': ('maha_border_to_dhule', 'MH Border to Dhule'),
            'dhule_yard':        ('dhule_yard', 'Dhule Yard'),
            'dhule_charging':    ('dhule_charging', 'Dhule Charging'),
            'dhule_unloading':   ('dhule_unloading', 'Unloading'),
        }
        dhule_to_dhar_map = {
            'dhule_yard':        ('dhule_yard', 'Dhule Yard'),
            'dhule_charging':    ('dhule_charging', 'Dhule Charging'),
            'dhule_to_maha_border': ('dhule_to_maha_border', 'Dhule to MH Border'),
            'maha_border':       ('maha_border', 'MH Border'),
            'maha_border_to_jhulwania': ('maha_border_to_jhulwania', 'MH Border to Jhulwania'),
            'jhulwania_yard':    ('jhulwania_yard', 'Jhulwania Yard'),
            'jhulwania_charging':('jhulwania_charging', 'Jhulwania Charging'),
            'jhulwania_to_manawar': ('jhulwania_to_manawar', 'Jhulwania to Manawar'),
            'manawar_yard':      ('manawar_yard', 'Manawar Yard'),
            'manawar_charging':  ('manawar_charging', 'Manawar Charging'),
            'manawar_loading':   ('manawar_loading', 'Loading'),
        }
        direction = entry.get('direction', '').lower()
        timeline = entry.get('timeline', [])
        checkpoints = []
        current_transit = None
        
        # Get the canonical UI order and mapping first
        if direction == 'dhar_to_dhule':
            canonical_order = list(dhar_to_dhule_map.keys())
            phase_map = dhar_to_dhule_map
        elif direction == 'dhule_to_dhar':
            canonical_order = list(dhule_to_dhar_map.keys())
            phase_map = dhule_to_dhar_map
        else:
            # Default to dhule_to_dhar if direction is unclear
            canonical_order = list(dhule_to_dhar_map.keys())
            phase_map = dhule_to_dhar_map
        
        # Build a lookup for all phases in the timeline
        # Handle both exact matches and normalized transit phase matches
        phase_data_map = {}
        for p in timeline:
            phase_name = p.get('phase', '')
            if not phase_name:
                continue
            
            # Add exact match (lowercased)
            phase_data_map[phase_name.lower()] = p
            
            # Handle transit phases - normalize different naming conventions
            if '_to_' in phase_name:
                # Normalize transit phase names to match canonical order
                normalized = phase_name.lower()
                # Handle maha_border variations
                normalized = normalized.replace('maha_border', 'maha_border')
                phase_data_map[normalized] = p
                
                # Also try with 'maha_border' variations for robustness
                if 'maha' in normalized:
                    alt_normalized = normalized.replace('maha', 'maha_border')
                    phase_data_map[alt_normalized] = p
        
        # Debug: Log phase mapping for troubleshooting
        if vehicle_number and timeline:
            logger.info(f"Phase mapping for {vehicle_number}: phases in data={list(phase_data_map.keys())}, canonical_order={canonical_order}")
        # Find the current phase based on actual timestamps
        import pytz
        
        # Get current time in IST (India Standard Time) since API data is in IST
        ist = pytz.timezone('Asia/Kolkata')
        current_time = datetime.now(ist).replace(tzinfo=None)  # Convert to naive IST time
        current_phase_idx = -1
        
        # Helper function to parse timestamps
        def parse_timestamp(time_str):
            if not time_str:
                return None
            try:
                # Handle ISO format with timezone (e.g., 2025-12-16T15:18:00+05:30)
                if 'T' in time_str and '+' in time_str:
                    # Parse ISO format with timezone and convert to IST
                    dt = datetime.fromisoformat(time_str)
                    # Convert to IST and then make naive for comparison
                    ist_dt = dt.astimezone(ist)
                    return ist_dt.replace(tzinfo=None)
                elif 'T' in time_str:
                    # ISO format without timezone - assume IST
                    dt = datetime.fromisoformat(time_str.replace('Z', ''))
                    return dt.replace(tzinfo=None)
                else:
                    # Standard format - assume already IST
                    dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
                    return dt.replace(tzinfo=None)
            except Exception as e:
                # Fallback: try to extract just the datetime part
                try:
                    # Remove timezone info and try again
                    clean_time = time_str.split('+')[0].split('Z')[0].replace('T', ' ')
                    return datetime.strptime(clean_time, "%Y-%m-%d %H:%M:%S")
                except:
                    return None
        
        # Find the most recent activity across ALL phases, then map it to canonical order
        most_recent_activity = None
        most_recent_phase_key = None
        
        # First pass: Find the most recent activity timestamp across all phases
        for key, phase in phase_data_map.items():
            end_time = parse_timestamp(phase.get('end', ''))
            start_time = parse_timestamp(phase.get('start', ''))
            
            # Check for currently active phase (between start and end)
            if start_time and end_time and start_time <= current_time <= end_time:
                most_recent_activity = current_time  # Currently active - highest priority
                most_recent_phase_key = key
                break
            elif start_time and not end_time and start_time <= current_time:
                # Ongoing phase (no end time) - second highest priority
                most_recent_activity = current_time
                most_recent_phase_key = key
                break
            elif end_time and end_time <= current_time:
                # Completed phase - track the most recent completion
                if most_recent_activity is None or end_time > most_recent_activity:
                    most_recent_activity = end_time
                    most_recent_phase_key = key
        
        # Second pass: Map the most recent phase back to canonical order
        current_phase_idx = -1
        if most_recent_phase_key and most_recent_activity:
            # Check if the most recent activity is within 2 hours
            if most_recent_activity == current_time:
                # Currently active - always show as live
                live_eligible = True
            else:
                # Recently completed - check recency
                time_since_activity = (current_time - most_recent_activity).total_seconds() / 3600
                live_eligible = (time_since_activity <= 2.0)
            
            if live_eligible:
                # Find this phase in the canonical order
                for idx, canonical_key in enumerate(canonical_order):
                    if canonical_key.lower() == most_recent_phase_key:
                        current_phase_idx = idx
                        break
        
        # Build checkpoints in canonical order - show all phases (existing + pending)
        checkpoints = []
        for idx, key in enumerate(canonical_order):
            if key.lower() in phase_data_map:
                # Phase exists in data - show actual data
                phase = phase_data_map[key.lower()]
                dur = phase.get('duration_seconds') or 0
                highlight_key, friendly_name = phase_map[key]
                
                # Check if this is a gap-filled historical phase
                is_gap_filled = phase.get('gap_filled', False)
                is_historical = phase.get('historical', False)
                
                # Calculate duration in minutes
                duration_text = int(dur // 60) if dur > 0 else 0
                
                if is_gap_filled:
                    # Gap-filled phase - show as completed historical with proper data
                    status = 'completed_historical'
                    # Gap-filled phases may have minimal duration, calculate delay if SLA available
                    phase_key = highlight_key
                    sla = PHASE_SLA.get(phase_key)
                    delay_seconds = 0
                    if sla == 0 and phase_key in ['manawar_yard', 'jhulwania_yard', 'dhule_yard']:
                        delay_seconds = dur
                    elif sla and dur > sla:
                        delay_seconds = dur - sla
                    is_current = False
                else:
                    # Regular current phase - apply SLA logic
                    phase_key = highlight_key
                    sla = PHASE_SLA.get(phase_key)
                    status = 'on_time'
                    delay_seconds = 0
                    if sla == 0 and phase_key in ['manawar_yard', 'jhulwania_yard', 'dhule_yard']:
                        if dur > 0:
                            status = 'delayed'
                            delay_seconds = dur
                    elif sla:
                        if dur > sla:
                            status = 'delayed'
                            delay_seconds = dur - sla
                        elif dur > sla * 0.9:
                            status = 'warning'
                    is_current = (idx == current_phase_idx)
                    
                if is_current:
                    current_transit = highlight_key
                
                # Extract time in HH:MM format from start/end timestamps
                def format_time_from_iso(iso_str):
                    if not iso_str or iso_str in ['Historical', 'Gap Filled', '']:
                        return ''
                    try:
                        # Try parsing ISO format
                        if 'T' in iso_str:
                            dt = datetime.fromisoformat(iso_str.replace('Z', '+00:00'))
                            return dt.strftime('%H:%M')
                        return iso_str  # Already formatted
                    except:
                        return iso_str
                
                # Use the 'time' field if available (from gap-fill), otherwise extract from 'start'
                # Prefer display_start/display_end with full date+time if available
                display_time = phase.get('display_start', '') or phase.get('time', '') or format_time_from_iso(phase.get('start', ''))
                display_end_time = phase.get('display_end', '') or phase.get('end_time', '') or format_time_from_iso(phase.get('end', ''))
                    
                checkpoints.append({
                    'name': friendly_name,
                    'time': display_time,
                    'end_time': display_end_time,
                    'status': status,
                    'is_current': is_current,
                    'duration_minutes': duration_text,
                    'delay_minutes': int(delay_seconds // 60) if delay_seconds > 0 else 0,
                    'phase_key': key,  # Add phase key for grouping
                    'is_historical': is_historical,
                    'is_gap_filled': is_gap_filled
                })
            else:
                # Phase not yet reached - ALWAYS show as pending (gray)
                # Do NOT predict colors for unvisited phases
                highlight_key, friendly_name = phase_map[key]
                
                checkpoints.append({
                    'name': friendly_name,
                    'time': '',  # No time for unvisited phases
                    'end_time': '',
                    'status': 'pending',  # ALWAYS pending (gray) for unvisited phases
                    'is_current': False,
                    'duration_minutes': 0,  # No duration data
                    'delay_minutes': 0,  # No delay data
                    'phase_key': key  # Add phase key for grouping
                })
        
        # Group checkpoints by location
        grouped_checkpoints = []
        # Define location groups
        location_groups = {
            'manawar': ['manawar_yard', 'manawar_charging', 'manawar_loading'],
            'jhulwania': ['jhulwania_yard', 'jhulwania_charging'],
            'dhule': ['dhule_yard', 'dhule_charging', 'dhule_unloading']
        }
        
        # Build grouped structure
        i = 0
        while i < len(checkpoints):
            current_checkpoint = checkpoints[i]
            phase_key = current_checkpoint['phase_key']
            
            # Check if this phase belongs to a location group
            location_name = None
            for loc, phases in location_groups.items():
                if phase_key in phases:
                    location_name = loc
                    break
            
            if location_name:
                # This is part of a location group
                group_phases = location_groups[location_name]
                group_checkpoints = []
                
                # Collect all checkpoints for this location that appear in order
                j = i
                while j < len(checkpoints) and checkpoints[j]['phase_key'] in group_phases:
                    group_checkpoints.append(checkpoints[j])
                    j += 1
                
                # Add the group
                grouped_checkpoints.append({
                    'type': 'group',
                    'location': location_name.capitalize(),
                    'checkpoints': group_checkpoints
                })
                
                i = j  # Move to next ungrouped checkpoint
            else:
                # This is a standalone checkpoint (transit)
                grouped_checkpoints.append({
                    'type': 'single',
                    'checkpoint': current_checkpoint
                })
                i += 1
        # Mark which transit box should be highlighted
        transit_highlight = None
        if current_transit:
            if 'manawar_to_jhulwania' in current_transit or 'jhulwania_to_manawar' in current_transit:
                transit_highlight = 'dhar_to_jhulwania'
            elif 'jhulwania_to_dhule' in current_transit or 'dhule_to_jhulwania' in current_transit:
                transit_highlight = 'jhulwania_to_dhule'
            elif 'dhule_to_maha_border' in current_transit or 'maha_border_to_dhule' in current_transit:
                transit_highlight = 'dhule_to_mh'
            elif 'maha_border_to_jhulwania' in current_transit or 'jhulwania_to_maha_border' in current_transit:
                transit_highlight = 'mh_to_jhulwania'
            elif 'jhulwania_to_dhar' in current_transit or 'dhar_to_jhulwania' in current_transit:
                transit_highlight = 'jhulwania_to_dhar'
        # ...existing code...
        # Calculate total duration and delay
        total_seconds = sum(cp.get('duration_seconds', 0) for cp in entry.get('timeline', []))
        total_duration = f"{total_seconds//3600:02d}:{(total_seconds%3600)//60:02d}"
        # Sum all per-phase delays (in seconds) - need to extract from grouped structure
        def extract_all_checkpoints(grouped_checkpoints):
            all_checkpoints = []
            for item in grouped_checkpoints:
                if item['type'] == 'group':
                    all_checkpoints.extend(item['checkpoints'])
                else:
                    all_checkpoints.append(item['checkpoint'])
            return all_checkpoints
        
        all_flat_checkpoints = extract_all_checkpoints(grouped_checkpoints)
        total_delay_seconds = sum(cp['delay_minutes'] * 60 for cp in all_flat_checkpoints if cp['delay_minutes'] > 0)
        total_delay = f"{total_delay_seconds//3600:02d}:{(total_delay_seconds%3600)//60:02d}"
        transit_status = 'delayed' if any(cp['status']=='delayed' for cp in all_flat_checkpoints) else ('warning' if any(cp['status']=='warning' for cp in all_flat_checkpoints) else 'on_time')
        
        return {
            'vehicle_number': vehicle_number,
            'route': entry.get('direction', ''),
            'total_duration': total_duration,
            'total_delay': total_delay,
            'checkpoints': grouped_checkpoints,  # Use grouped checkpoints
            'transit_status': transit_status,
            'transit_highlight': transit_highlight
        }

    trucks = [map_timeline_to_truck(vn, entry) for vn, entry in timeline_data.items()]
    
    # Fetch driver information for all trucks
    from roster.models import HorseTrolleyAssignment
    
    # Get all assignments with driver details in a single query
    assignments = HorseTrolleyAssignment.objects.select_related('driver').filter(
        horse__horse_number__in=[truck['vehicle_number'] for truck in trucks]
    )
    
    # Create a mapping of vehicle number to driver details
    driver_map = {}
    for assignment in assignments:
        driver_map[assignment.horse.horse_number] = {
            'driver_name': assignment.driver.employee_name if assignment.driver else None,
            'driver_phone': assignment.driver.phone if assignment.driver else None,
        }
    
    # Add driver information to each truck
    for truck in trucks:
        driver_info = driver_map.get(truck['vehicle_number'], {})
        truck['driver_name'] = driver_info.get('driver_name')
        truck['driver_phone'] = driver_info.get('driver_phone')
    
    # Sort by delay (delayed first)
    trucks.sort(key=lambda x: x['total_delay'], reverse=True)
    on_time_count = sum(1 for truck in trucks if truck['total_delay'] == '00:00')
    delayed_count = len(trucks) - on_time_count
    
    # Add JSON output support for testing
    if request.GET.get('format') == 'json':
        return JsonResponse({
            'trucks': trucks,
            'on_time_count': on_time_count,
            'delayed_count': delayed_count,
            'total_trucks': len(trucks)
        })
    
    return render(request, 'livetracker/timelineTable.html', {
        'trucks': trucks,
        'on_time_count': on_time_count,
        'delayed_count': delayed_count,
        'total_trucks': len(trucks)
    })


@login_required
@require_http_methods(["POST"])
def submit_feedback(request):
    """Handle feedback submission from LiveTracker with optional screenshot"""
    import json
    from .models.livetracker_feedback import LiveTrackerFeedback
    
    try:
        # Check if it's FormData (with file) or JSON
        if request.content_type and 'multipart/form-data' in request.content_type:
            # FormData submission (with screenshot)
            feedback_type = request.POST.get('feedback_type')
            title = request.POST.get('title', '').strip()
            description = request.POST.get('description', '').strip()
            page_url = request.POST.get('page_url', request.META.get('HTTP_REFERER', ''))
            browser = request.POST.get('browser', '')
            os = request.POST.get('os', '')
            device = request.POST.get('device', '')
            screenshot = request.FILES.get('screenshot')
        else:
            # JSON submission (without screenshot)
            data = json.loads(request.body)
            feedback_type = data.get('feedback_type')
            title = data.get('title', '').strip()
            description = data.get('description', '').strip()
            page_url = data.get('page_url', request.META.get('HTTP_REFERER', ''))
            browser = data.get('browser', '')
            os = data.get('os', '')
            device = data.get('device', '')
            screenshot = None
        
        # Validation
        if not feedback_type or feedback_type not in ['bug', 'feature']:
            return JsonResponse({
                'success': False,
                'error': 'Invalid feedback type'
            }, status=400)
        
        if not title:
            return JsonResponse({
                'success': False,
                'error': 'Title is required'
            }, status=400)
        
        if not description:
            return JsonResponse({
                'success': False,
                'error': 'Description is required'
            }, status=400)
        
        # Create feedback entry
        feedback = LiveTrackerFeedback.objects.create(
            feedback_type=feedback_type,
            title=title,
            description=description,
            reported_by=request.user,
            page_url=page_url,
            browser=browser,
            os=os,
            device=device,
            status='open',
            screenshot=screenshot if screenshot else None
        )
        
        return JsonResponse({
            'success': True,
            'message': 'Feedback submitted successfully!',
            'feedback_id': feedback.id,
            'has_screenshot': bool(screenshot)
        })
        
    except Exception as e:
        logger.error(f"Error submitting feedback: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': 'An error occurred while submitting feedback'
        }, status=500)


@login_required
@require_http_methods(["GET"])
def download_charging_report(request, registration_number):
    """
    Download Excel report of charging sessions for a vehicle (optionally for a date).
    """
    import logging
    logger = logging.getLogger("livetracker.charging_report")
    date = request.GET.get("date")
    domain = settings.SMARTFASTAPI_DOMAIN
    headers = {}
    if hasattr(settings, 'SMARTFASTAPI_ACCESS_KEY') and settings.SMARTFASTAPI_ACCESS_KEY:
        headers['x-api-key'] = settings.SMARTFASTAPI_ACCESS_KEY
    api_url = f"{domain}/vehicleiplt"
    params = {"vehicle_no": registration_number}
    if date:
        params["date"] = date
    response = requests.get(api_url, params=params, headers=headers, timeout=15)
    if response.status_code != 200:
        logger.error(f"Failed to fetch vehicle data for {registration_number} (status {response.status_code})")
        return HttpResponse("Failed to fetch vehicle data", status=400)
    points = response.json()
    logger.info(f"Fetched {len(points) if isinstance(points, list) else 0} points for {registration_number} (date={date})")
    charging_points = [p for p in points if str(p.get('vehicle_status', '')).lower() == 'charging' and p.get('gps_time')]
    logger.info(f"Found {len(charging_points)} charging points with valid gps_time")
    sessions = aggregate_charging_sessions(points)
    logger.info(f"Aggregated {len(sessions)} charging sessions")
    df = charging_sessions_to_dataframe(sessions)
    # Generate Excel in memory using BytesIO
    import io
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False)
    output.seek(0)
    excel_data = output.read()
    response = HttpResponse(excel_data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="charging_report_{registration_number}.xlsx"'
    return response

@login_required
@require_http_methods(["GET"])
def download_stoppage_report(request, registration_number):
    """
    Download Excel report of stoppage sessions for a vehicle (optionally for a date).
    """
    date = request.GET.get("date")
    domain = settings.SMARTFASTAPI_DOMAIN
    headers = {}
    if hasattr(settings, 'SMARTFASTAPI_ACCESS_KEY') and settings.SMARTFASTAPI_ACCESS_KEY:
        headers['x-api-key'] = settings.SMARTFASTAPI_ACCESS_KEY
    api_url = f"{domain}/vehicleiplt"
    params = {"vehicle_no": registration_number}
    if date:
        params["date"] = date
    response = requests.get(api_url, params=params, headers=headers, timeout=15)
    if response.status_code != 200:
        return HttpResponse("Failed to fetch vehicle data", status=400)
    points = response.json()
    sessions = aggregate_stoppage_sessions(points)
    df = stoppage_sessions_to_dataframe(sessions)
    # Generate Excel in memory using BytesIO
    import io
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False)
    output.seek(0)
    excel_data = output.read()
    response = HttpResponse(excel_data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="stoppage_report_{registration_number}.xlsx"'
    return response
