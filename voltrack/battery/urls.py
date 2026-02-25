from django.urls import path
from . import views
app_name = 'battery'

urlpatterns = [
    path('health-overview/', views.battery_health_overview, name='health_overview'),
    path('health-drilldown/', views.battery_health_drilldown, name='health_drilldown'),
    path('fleet-mileage/', views.battery_fleet_mileage, name='fleet_mileage'),
    path('energy-consumption/', views.battery_energy_consumption, name='energy_consumption'),
    path('energy-consumption/api/', views.battery_energy_consumption_api, name='energy_consumption_api'),
    path('energy-comparison/', views.battery_energy_comparison, name='energy_comparison'),
    path('energy-comparison/api/', views.battery_energy_comparison_api, name='energy_comparison_api'),
    path('temp-vs-soc/', views.battery_temp_vs_soc, name='temp_vs_soc'),
]