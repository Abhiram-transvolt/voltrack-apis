from django.urls import path
from . import views
app_name = 'vehicle'

urlpatterns = [
    path('alerts/', views.vehicle_alerts, name='vehicle_alerts'),
    path('soc-jumps-and-drops/', views.vehicle_soc_jumps_and_drops, name='vehicle_soc_jumps_and_drops'),
    path('fleet-high-temperature/', views.vehicle_fleet_high_temperature, name='vehicle_fleet_high_temperature'),
    path('api/vehicle-temp-history/', views.vehicle_temp_history_api, name='vehicle_temp_history_api'),
    path('min-max-voltage/', views.vehicle_min_max_voltage, name='vehicle_min_max_voltage'),
    path('tear-sheet/', views.vehicle_tear_sheet, name='vehicle_tear_sheet'),
]
