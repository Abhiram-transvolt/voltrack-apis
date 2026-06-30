from django.urls import path
from . import views
app_name = 'reports'

urlpatterns = [
    path('billing-report/', views.billing_report, name='billing_report'),
    path('degradation-report/', views.degradation_report, name='degradation_report'),
    path('disconnection-report/', views.disconnection_report, name='disconnection_report'),
    path('energy-efficiency-report/', views.energy_efficiency_report, name='energy_efficiency_report'),
    path('temperature-report/', views.temperature_report, name='temperature_report'),
    path('mileage-report/', views.mileage_report, name='mileage_report'),
    path('non-billable-report/', views.non_billable_report, name='non_billable_report'),
    path('regen-report/', views.regen_report, name='regen_report'),
    path('trip-report/', views.trip_report, name='trip_report'),
    path('incident-report/', views.incident_report, name='incident_report'),
    path('low-soc/', views.low_soc_report, name='low_soc_report'),
    path('low-soc/api/live/', views.low_soc_live_api, name='low_soc_live_api'),
    path("speed-violations/", views.speed_violation_report, name="speed_violation_report"),
    path("speed-vs-time/", views.speed_vs_time_report, name="speed_vs_time_report"),
    path("speed-vs-time/api/", views.speed_vs_time_report_api, name="speed_vs_time_report_api"),
    path('soc-jumps-drops/', views.soc_jumps_drops_report, name='soc_jumps_drops_report'),
    path('temperature-differential/', views.temperature_differential_report, name='temperature_differential_report'),
    path('high-temperature-events/', views.high_temperature_events_report, name='high_temperature_events_report'),
    path('voltage-differential/', views.voltage_differential_report, name='voltage_differential_report'),
    path('voltage-differential/fullday-api/', views.voltage_fullday_api, name='voltage_fullday_api'),
    path('battery-intervention/', views.battery_intervention_report, name='battery_intervention_report'),
    path('battery-intervention/download/', views.battery_intervention_report_download_csv, name='battery_intervention_report_download_csv'),
    path('battery-intervention/download/full/', views.battery_intervention_report_download_full_csv, name='battery_intervention_report_download_full_csv'),
    path('battery-intervention/vehicle-api/', views.battery_intervention_vehicle_api, name='battery_intervention_vehicle_api'),
    path('battery-intervention/drilldown-api/', views.battery_intervention_drilldown_api, name='battery_intervention_drilldown_api'),
]
