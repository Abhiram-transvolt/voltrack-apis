from django.urls import path
from . import views
app_name = 'vehicle'

urlpatterns = [
    path('alerts/', views.vehicle_alerts, name='vehicle_alerts'),
    path('soc-jumps-and-drops/', views.vehicle_soc_jumps_and_drops, name='vehicle_soc_jumps_and_drops'),
    path('fleet-high-temperature/', views.vehicle_fleet_high_temperature, name='vehicle_fleet_high_temperature'),
    path('api/vehicle-temp-history/', views.vehicle_temp_history_api, name='vehicle_temp_history_api'),
    path('min-max-voltage/', views.vehicle_min_max_voltage, name='vehicle_min_max_voltage'),
    path('api/voltage-differential/', views.vehicle_voltage_diff_api, name='vehicle_voltage_diff_api'),
    path('tear-sheet/', views.vehicle_tear_sheet, name='vehicle_tear_sheet'),
    path('all-alerts/', views.vehicle_all_alerts, name='vehicle_all_alerts'),
    path('battery-intervention-logs/', views.battery_intervention_logs, name='battery_intervention_logs'),
    path('battery-intervention-logs/create/', views.battery_intervention_log_create, name='battery_intervention_log_create'),
    path('battery-intervention-logs/<int:log_id>/edit/', views.battery_intervention_log_update, name='battery_intervention_log_update'),
    path('battery-intervention-logs/<int:log_id>/delete/', views.battery_intervention_log_delete, name='battery_intervention_log_delete'),
    path('battery-intervention-logs/<int:log_id>/attachments/', views.battery_intervention_log_attachments, name='battery_intervention_log_attachments'),
    path('battery-intervention-logs/<int:log_id>/details/', views.battery_intervention_log_details_api, name='battery_intervention_log_details_api'),
    path('battery-intervention-logs/download/csv/', views.battery_intervention_logs_download_csv, name='battery_intervention_logs_download_csv'),
    path('masters/vehicle-master/', views.vehicle_master, name='vehicle_master'),
]
