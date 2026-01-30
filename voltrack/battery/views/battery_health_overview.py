from django.shortcuts import render
from django.contrib.auth.decorators import login_required


@login_required
def battery_health_overview(request):
    """
    View for displaying battery health overview dashboard.
    Shows summary statistics and detailed battery health metrics.
    """
    context = {
        'total_vehicles': 0,
        'healthy_count': 0,
        'warning_count': 0,
        'critical_count': 0,
        'battery_data': [],
    }
    
    # TODO: Add logic to fetch actual battery health data from database
    # Example:
    # from battery.models import BatteryHealth
    # battery_data = BatteryHealth.objects.all()
    # context['battery_data'] = battery_data
    # context['total_vehicles'] = battery_data.count()
    
    return render(request, 'battery/battery_health_overview.html', context)
