from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from datetime import timedelta, date, datetime
from django.conf import settings
from ..models import HorseTrolleyAssignment, TransportMaster
from ..services.smartfastservice import fetch_vehicles_for_date
import logging
from livetracker.timebox import build_timebox_for_vehicle
from livetracker.analytics.analytics_service import calculate_energy_efficiency_analytics
from livetracker.analytics.distance_utils import calculate_trip_analytics

logger = logging.getLogger(__name__)


@login_required
def active_vehicles_report(request):
    """
    Display active vehicles report for a selected date
    Shows all vehicles that transmitted data on the selected date
    """
    
    # Get selected date from request, default to today
    selected_date_str = request.GET.get('date', '')
    if selected_date_str:
        try:
            selected_date = datetime.strptime(selected_date_str, '%Y-%m-%d').date()
        except ValueError:
            selected_date = date.today()
    else:
        selected_date = date.today()
    
    # Fetch vehicle data for the selected date from API
    api_data = fetch_vehicles_for_date(selected_date)
    
    # Process vehicle data - keep only latest record per vehicle for that day
    vehicles_dict = {}
    
    # Group records by vehicle number for timebox analysis
    vehicle_records = {}
    for rec in api_data:
        vehicle_no = rec.get("vehicle_no")
        if vehicle_no:
            if vehicle_no not in vehicle_records:
                vehicle_records[vehicle_no] = []
            vehicle_records[vehicle_no].append(rec)
    # Group records by vehicle number for timebox analysis
    vehicle_records = {}
    for rec in api_data:
        vehicle_no = rec.get("vehicle_no")
        if vehicle_no:
            if vehicle_no not in vehicle_records:
                vehicle_records[vehicle_no] = []
            vehicle_records[vehicle_no].append(rec)
    
    # Process each vehicle
    for vehicle_no, records in vehicle_records.items():
        try:
            # Get latest record for display
            latest_rec = max(records, key=lambda r: r.get("last_connected", ""), default=None)
            if not latest_rec:
                continue
                
            # Parse last connected timestamp
            last_connected_str = latest_rec.get("last_connected")
            last_connected_dt = None
            if last_connected_str:
                try:
                    if 'T' in last_connected_str:
                        last_connected_dt = datetime.fromisoformat(last_connected_str.replace('Z', '+00:00'))
                    else:
                        last_connected_dt = datetime.strptime(last_connected_str, "%d-%m-%Y %H:%M")
                except Exception:
                    pass
            
            # Get vehicle info from database
            try:
                vehicle_obj = TransportMaster.objects.get(horse_number=vehicle_no)
            except TransportMaster.DoesNotExist:
                vehicle_obj = None
            
            # Get latest assignment for this vehicle on this date
            latest_assignment = None
            try:
                latest_assignment = HorseTrolleyAssignment.objects.filter(
                    horse__horse_number=vehicle_no,
                    assigned_date__date=selected_date
                ).select_related('driver', 'horse').order_by('-assigned_date').first()
            except Exception:
                pass
            
            # Build timebox to get route direction
            timebox_route = None
            try:
                timebox_data = build_timebox_for_vehicle(records)
                direction = timebox_data.get("direction")
                if direction == "dhar_to_dhule":
                    timebox_route = "DHAR_TO_DHULE"
                elif direction == "dhule_to_dhar":
                    timebox_route = "DHULE_TO_DHAR"
            except Exception as e:
                pass  # Silent failure
            
            # Calculate daily distance and efficiency using analytics service
            daily_km = 0.0
            efficiency_kwh_per_km = None
            efficiency_km_per_soc = None
            try:
                # Use the same analytics functions as the rest of the application
                trip_analytics = calculate_trip_analytics(records)
                daily_km = trip_analytics.get("total_distance", 0.0)
                
                # Calculate efficiency using the complete analytics service function
                efficiency_analytics = calculate_energy_efficiency_analytics(records)
                if efficiency_analytics.get("status") == "Success":
                    raw_data = efficiency_analytics.get("raw_data", {})
                    efficiency_kwh_per_km = raw_data.get("eff_kwh_per_km")
                    efficiency_km_per_soc = raw_data.get("eff_km_per_soc")
            except Exception as e:
                logger.debug(f"Distance/efficiency calculation failed for {vehicle_no}: {e}")
            
            # Prefer assignment route, fall back to timebox route if not present or empty
            assignment_route = latest_assignment.route if (latest_assignment and latest_assignment.route) else None
            route = assignment_route or timebox_route
            
            vehicles_dict[vehicle_no] = {
                'vehicle_no': vehicle_no,
                'vehicle_obj': vehicle_obj,
                'last_connected': last_connected_dt,
                'last_connected_str': last_connected_str,
                'status': latest_rec.get("vehicle_status", "Unknown"),
                'soc': latest_rec.get("soc"),
                'gps_location': latest_rec.get("gps_location"),
                'latest_assignment': latest_assignment,
                'route': route,  # Route from assignment or timebox
                'daily_km': daily_km,
                'efficiency_kwh_per_km': efficiency_kwh_per_km,  # Industry standard (kWh/km)
                'efficiency_km_per_soc': efficiency_km_per_soc,  # Alternative metric (km/%SOC)
            }
        except Exception as e:
            logger.error(f"Error processing vehicle {vehicle_no}: {str(e)}")
            continue
    
    # Convert dict to list and sort by last_connected (most recent first)
    active_vehicles = list(vehicles_dict.values())
    active_vehicles.sort(key=lambda x: x.get('last_connected') or datetime.min, reverse=True)
    
    context = {
        'vehicles': active_vehicles,
        'current_time': timezone.now(),
        'total_count': len(active_vehicles),
        'selected_date': selected_date,
    }
    
    return render(request, 'reports/active_vehicles.html', context)
    