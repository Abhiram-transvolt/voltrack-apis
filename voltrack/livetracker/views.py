# livetracker/views.py
from django.shortcuts import render
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from datetime import timedelta
from django.conf import settings
import requests
import logging
from .analytics.analytics_service import format_analytics_response
from .models import VehicleAlert
from .alertService.telegram import send_telegram_message
from dotenv import load_dotenv

logger = logging.getLogger(__name__)


def all_view(request):
    # Returns the All Vehicles view (map with tails)
    return render(request, "livetracker/dashboard.html")


def vehicle_view(request, registration_number):
    # Returns single-vehicle analytics + playback page
    return render(
        request,
        "livetracker/vehicle.html",
        {"registration_number": registration_number},
    )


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


@csrf_exempt
@require_http_methods(["GET"])
def vehicle_analytics_api(request, registration_number):
    """
    API endpoint to get analytics for a specific vehicle.
    Uses the analytics functions from the analytics module.
    """

    domain = settings.SMARTFASTAPI_DOMAIN
    try:
        # Fetch vehicle data from the external API
        api_url = f"{domain}/one/vehicleiplt/{registration_number}"
        logger.info(f"Fetching analytics data from: {api_url}")
        response = requests.get(api_url, timeout=10)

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


@require_http_methods(["GET"])
def reverse_geocode(request):
    """
    Proxy endpoint for reverse geocoding using Nominatim.
    Solves CORS issues and provides proper User-Agent header.
    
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
        
        # Make request to Nominatim with proper headers
        nominatim_url = f"https://nominatim.openstreetmap.org/reverse"
        params = {
            'format': 'json',
            'lat': lat_float,
            'lon': lon_float,
            'zoom': 18,
            'addressdetails': 1
        }
        
        headers = {
            'User-Agent': 'VoltrackFleetManagement/1.0 (contact@transvolt.com)',
            'Accept': 'application/json'
        }
        
        logger.info(f"🌐 Geocoding request: lat={lat_float}, lon={lon_float}")
        
        # Make request with timeout
        response = requests.get(
            nominatim_url, 
            params=params, 
            headers=headers,
            timeout=10
        )
        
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
            
            return JsonResponse({
                "success": True,
                "address": address,
                "full_data": data
            })
            
        elif response.status_code == 403:
            logger.error(f"❌ Nominatim 403 Forbidden - Rate limit or blocked")
            return JsonResponse(
                {"success": False, "error": "Geocoding service temporarily unavailable (rate limit)"}, 
                status=503
            )
            
        elif response.status_code == 429:
            logger.error(f"❌ Nominatim 429 Too Many Requests")
            return JsonResponse(
                {"success": False, "error": "Too many geocoding requests. Please wait."}, 
                status=429
            )
            
        else:
            logger.error(f"❌ Nominatim error: {response.status_code}")
            return JsonResponse(
                {"success": False, "error": f"Geocoding service error: {response.status_code}"}, 
                status=response.status_code
            )
        
    except requests.exceptions.Timeout:
        logger.error("❌ Geocoding timeout")
        return JsonResponse(
            {"success": False, "error": "Geocoding request timeout"}, 
            status=504
        )
        
    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Geocoding request error: {str(e)}")
        return JsonResponse(
            {"success": False, "error": "Geocoding service unavailable"}, 
            status=503
        )
        
    except Exception as e:
        logger.error(f"❌ Geocoding error: {str(e)}")
        return JsonResponse(
            {"success": False, "error": "Internal server error"}, 
            status=500
        )
