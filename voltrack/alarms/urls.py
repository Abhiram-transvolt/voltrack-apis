from django.urls import path
from alarms.views.low_soc_alarms import low_soc_alarms
from alarms.views.high_temperature_alarms import high_temperature_alarms
from alarms.views.over_and_under_voltage import over_and_under_voltage
app_name = 'alarms'

urlpatterns = [
    path('low-soc-alarms/', low_soc_alarms, name='low_soc_alarms'),
    path('high-temp-alarms/', high_temperature_alarms, name='high_temp_alarms'),
    path('over-and-under-voltage-alarms/', over_and_under_voltage, name='over_under_voltage_alarms'),
]
