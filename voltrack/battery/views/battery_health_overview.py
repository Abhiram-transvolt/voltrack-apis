from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings
from battery.services.voltrack_api_service import VoltrackAPIService
from collections import defaultdict
from datetime import datetime, timedelta
import logging
import json

logger = logging.getLogger(__name__)


@login_required
def battery_health_overview(request):
    """
    View for displaying battery health overview dashboard.
    Shows summary statistics and detailed battery health metrics.
    """
    
    def _format_datetime(dt_string):
        """Format ISO datetime string to readable format"""
        if not dt_string:
            return 'N/A'
        try:
            # Parse ISO format datetime
            dt = datetime.fromisoformat(dt_string.replace('+05:30', ''))
            return dt.strftime('%b %d, %Y')
        except (ValueError, AttributeError):
            return dt_string
    
    context = {
        'total_vehicles': 0,
        'healthy_count': 0,
        'warning_count': 0,
        'critical_count': 0,
        'avg_fleet_soh': 0,
        'battery_data': [],
        'health_distribution': {
            'healthy': 0,
            'warning': 0,
            'critical': 0
        },
        'trend_data': [],
        'scatter_data': [],
        'error_message': None
    }
    
    try:
        # Initialize the Voltrack API service
        api_service = VoltrackAPIService()
        vendor = getattr(settings, 'VOLTRACK_VENDOR', 'intangles')
        
        # Fetch vehicle SOH daily data for the last 30 days
        end_date = datetime.now().date()
        start_date = end_date - timedelta(days=30)
        
        soh_data = api_service.get_vehicle_soh_daily(
            start_date=start_date.strftime('%Y-%m-%d'),
            end_date=end_date.strftime('%Y-%m-%d')
        )
        
        logger.info(f"Vehicle SOH Daily Data: {soh_data}")
        
        # Try to fetch distance data (don't fail if it errors)
        distance_data = None
        try:
            distance_data = api_service.get_latest_vehicle_distance(vendor=vendor)
            logger.info(f"Vehicle Distance Data fetched successfully")
        except Exception as e:
            logger.warning(f"Could not fetch distance data: {e}")
        
        if soh_data and 'data' in soh_data:
            raw_data = soh_data['data']
            
            # Create distance lookup dictionary (if available)
            distance_dict = {}

            if distance_data and 'data' in distance_data:
                for record in distance_data['data']:
                    reg_num = record.get('registration_number')
                    distance = record.get('total_vehicle_distance')

                    if not reg_num:
                        continue

                    try:
                        distance = float(distance)
                    except (TypeError, ValueError):
                        continue

                    # ✅ Keep first valid OR replace only if distance is greater
                    if reg_num not in distance_dict:
                        distance_dict[reg_num] = distance
                    else:
                        # Never let 0 overwrite a valid odometer
                        if distance > 0 and distance_dict[reg_num] == 0:
                            distance_dict[reg_num] = distance
                        elif distance > distance_dict[reg_num]:
                            distance_dict[reg_num] = distance


            
            # Get unique vehicles (latest record per vehicle)
            vehicles_dict = {}
            for record in raw_data:
                reg_num = record['registration_number']
                if reg_num not in vehicles_dict:
                    vehicles_dict[reg_num] = record
                else:
                    # Keep the latest snapshot
                    existing_time = datetime.fromisoformat(vehicles_dict[reg_num]['snapshot_datetime'])
                    current_time = datetime.fromisoformat(record['snapshot_datetime'])
                    if current_time > existing_time:
                        vehicles_dict[reg_num] = record
            
            # Calculate summary statistics
            context['total_vehicles'] = len(vehicles_dict)
            
            healthy_count = 0
            warning_count = 0
            critical_count = 0
            
            # Process each vehicle's latest data
            battery_details = []
            scatter_plot_data = []
            
            for reg_num, vehicle in vehicles_dict.items():
                soh = vehicle.get('soh', 0)
                health_status = vehicle.get('health_status', 'unknown')
                snapshot_dt = vehicle.get('snapshot_datetime', '')
                
                # Extract date from snapshot for distance matching
                odometer = distance_dict.get(reg_num, 0)

                
                # Categorize based on SOH
                if soh >= 80:
                    healthy_count += 1
                    status_class = 'healthy'
                    status_color = 'green'
                elif soh >= 50:
                    warning_count += 1
                    status_class = 'warning'
                    status_color = 'yellow'
                else:
                    critical_count += 1
                    status_class = 'critical'
                    status_color = 'red'
                
                battery_details.append({
                    'registration_number': reg_num,
                    'vendor': vehicle.get('vendor', 'N/A'),
                    'spv': vehicle.get('spv', 'N/A'),
                    'soh': soh,
                    'health_status': health_status,
                    'status_class': status_class,
                    'status_color': status_color,
                    'snapshot_datetime': _format_datetime(vehicle.get('snapshot_datetime', '')),
                    # Placeholder values for fields not in API
                    'charge_cycles': 'N/A',
                    'current_soc': 'N/A',
                    'temperature': 'N/A'
                })
                
                # Add to scatter plot if both SOH and odometer are valid
                if soh > 0:
                    scatter_plot_data.append({
                        'registration_number': reg_num,
                        'soh': float(soh),
                        'odometer': round(float(odometer), 2),
                        'status_color': status_color
                    })
            
            context['healthy_count'] = healthy_count
            context['warning_count'] = warning_count
            context['critical_count'] = critical_count
            context['battery_data'] = sorted(battery_details, key=lambda x: x['soh'], reverse=False)
            
            # Sort and prepare scatter data
            scatter_plot_data_sorted = sorted(scatter_plot_data, key=lambda x: x['soh'], reverse=False)
            context['scatter_data'] = scatter_plot_data_sorted
            context['scatter_data_json'] = json.dumps(scatter_plot_data_sorted)
            
            # -----------------------------
            # Scatter plot Y-axis scaling
            # -----------------------------
            if scatter_plot_data_sorted:
                min_soh = min(item['soh'] for item in scatter_plot_data_sorted)
                scatter_y_min = max(0, round(min_soh - 1, 1))
            else:
                scatter_y_min = 0

            context['scatter_y_min'] = scatter_y_min
            context['scatter_y_max'] = 100

            # Calculate average fleet SOH
            if battery_details:
                total_soh = sum(vehicle['soh'] for vehicle in battery_details)
                context['avg_fleet_soh'] = round(total_soh / len(battery_details), 1)
            else:
                context['avg_fleet_soh'] = 0
            
            # Health distribution for pie chart
            context['health_distribution'] = {
                'healthy': healthy_count,
                'warning': warning_count,
                'critical': critical_count
            }
            
            # Calculate trend data (average SOH per day for last 30 days)
            daily_soh = defaultdict(list)
            for record in raw_data:
                try:
                    snapshot_dt = datetime.fromisoformat(record['snapshot_datetime'])
                    date_key = snapshot_dt.date().strftime('%Y-%m-%d')
                    soh_value = record.get('soh', 0)
                    if soh_value:
                        daily_soh[date_key].append(float(soh_value))
                except (ValueError, TypeError) as e:
                    logger.warning(f"Error parsing date for trend: {e}")
                    continue
            
            # Calculate average SOH per day
            trend_data = []
            for date_key in sorted(daily_soh.keys()):
                soh_values = daily_soh[date_key]
                avg_soh = sum(soh_values) / len(soh_values) if soh_values else 0
                trend_data.append({
                    'date': date_key,
                    'avg_soh': round(avg_soh, 2),
                    'vehicle_count': len(soh_values)
                })
            
            context['trend_data'] = trend_data
            
            # Prepare data for JavaScript charts
            context['trend_labels'] = [item['date'] for item in trend_data]
            context['trend_values'] = [item['avg_soh'] for item in trend_data]
            
    except Exception as e:
        error_msg = f"Error fetching vehicle SOH data: {str(e)}"
        logger.error(error_msg)
        context['error_message'] = error_msg
    
    return render(request, 'battery/battery_health_overview.html', context)