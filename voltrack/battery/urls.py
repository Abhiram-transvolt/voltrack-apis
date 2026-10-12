from django.urls import path
from . import views
from .views.admin import battery_master, battery_swap_history, charger_master
from battery.views.battery_health_overview import fleet_soh_trend_60d_api, vehicle_soh_history_api, fleet_soh_lifetime_api, fleet_soh_degradation_api
from battery.views.battery_temp_vs_soc import battery_temp_vs_soc, battery_temp_vs_soc_api
from battery.views.pack_voltage_imbalance import (
    pack_voltage_imbalance_view, pack_voltage_imbalance_api, pack_voltage_imbalance_live_api,
)
from battery.views.pack_soc_imbalance import (
    pack_soc_imbalance_view, pack_soc_imbalance_api, pack_soc_imbalance_live_api,
)
from battery.api import battery_master_api

app_name = 'battery'

urlpatterns = [
    path('health-overview/', views.battery_health_overview, name='health_overview'),
    path('health-drilldown/', views.battery_health_drilldown, name='health_drilldown'),
    path('fleet-mileage/', views.battery_fleet_mileage, name='fleet_mileage'),
    path('energy-consumption/', views.battery_energy_consumption, name='energy_consumption'),
    path('energy-consumption/api/', views.battery_energy_consumption_api, name='energy_consumption_api'),
    path('energy-comparison/', views.battery_energy_comparison, name='energy_comparison'),
    path('energy-comparison/api/', views.battery_energy_comparison_api, name='energy_comparison_api'),
    path('temp-vs-soc/', battery_temp_vs_soc, name='battery_temp_vs_soc'),
    path('temp-vs-soc/', battery_temp_vs_soc, name='temp_vs_soc'),  # Alias for backward compatibility
    path('api/temp-vs-soc/', battery_temp_vs_soc_api, name='battery_temp_vs_soc_api'),
    path('api/fleet-soh-trend-60d/', fleet_soh_trend_60d_api, name='fleet_soh_trend_60d_api'),
    path('api/vehicle-soh-history/', vehicle_soh_history_api, name='vehicle_soh_history_api'),
    path('api/fleet-soh-lifetime/', fleet_soh_lifetime_api, name='fleet_soh_lifetime_api'),
    path('api/fleet-soh-degradation/', fleet_soh_degradation_api, name='fleet_soh_degradation_api'),
    path('pack-voltage-imbalance/', pack_voltage_imbalance_view, name='pack_voltage_imbalance'),
    path('api/pack-voltage-imbalance/', pack_voltage_imbalance_api, name='pack_voltage_imbalance_api'),
    path('api/pack-voltage-imbalance/live/', pack_voltage_imbalance_live_api, name='pack_voltage_imbalance_live_api'),
    path('pack-soc-imbalance/', pack_soc_imbalance_view, name='pack_soc_imbalance'),
    path('api/pack-soc-imbalance/', pack_soc_imbalance_api, name='pack_soc_imbalance_api'),
    path('api/pack-soc-imbalance/live/', pack_soc_imbalance_live_api, name='pack_soc_imbalance_live_api'),
    
    # Battery Master and Swap History
    path('master/', battery_master.battery_master_list, name='battery_master_list'),
    path('swap-history/', battery_swap_history.battery_swap_history_list, name='swap_history_list'),
    path('charger-master/', charger_master.charger_master_list, name='charger_master_list'),

    # Django Ninja API for Battery Master + Usage History
    path('api/battery-master/', battery_master_api.urls),
]