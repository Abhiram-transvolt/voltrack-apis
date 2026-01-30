from django.shortcuts import render
from django.contrib.auth.decorators import login_required


@login_required
def battery_temp_vs_soc(request):
    """
    View for displaying battery temperature vs SOC dashboard.
    Shows temperature trends across state of charge levels.
    """
    context = {
    }
    
    # TODO: Add logic to fetch actual battery health data from database
    # Example:
    # from battery.models import BatteryHealth
    # battery_data = BatteryHealth.objects.all()
    # context['battery_data'] = battery_data
    # context['total_vehicles'] = battery_data.count()
    
    return render(request, 'battery/battery_temp_vs_soc.html', context)
    