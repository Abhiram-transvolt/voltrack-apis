from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.conf import settings
from vehicle.service.webhook_Service import fetch_alerts
from datetime import datetime

@login_required
def vehicle_alerts(request):
    """
    View for displaying vehicle alerts from webhook.
    """
    # Get current project from session (default to ULTRATECH)
    spv = request.session.get("selected_project", "ULTRATECH")
    # Map project to vendor using settings
    vendor = getattr(settings, 'TWINS_VENDOR', 'intangles')
    
    # Get vehicle number from query parameter if provided
    vehicle_number = request.GET.get('vehicle_number', None)
    
    # Fetch alerts
    alerts = fetch_alerts(vendor=vendor, page=1, vehicle_number=vehicle_number)
    
    # Calculate severity counts
    critical_count = 0
    high_count = 0
    major_count = 0
    minor_count = 0
    
    if alerts.get("success") and alerts.get("results"):
        for alert in alerts["results"]:
            severity = alert.get("severity", "")
            if severity == "Critical":
                critical_count += 1
            elif severity == "High":
                high_count += 1
            elif severity == "Major":
                major_count += 1
            elif severity == "Minor":
                minor_count += 1
            
            # Parse event_timestamp string to datetime object
            if alert.get("event_timestamp"):
                try:
                    alert["event_timestamp"] = datetime.fromisoformat(alert["event_timestamp"])
                except (ValueError, TypeError):
                    pass  # Keep original string if parsing fails

    context = {
        "alerts": alerts,
        "spv": spv,
        "vendor": vendor,
        "critical_count": critical_count,
        "high_count": high_count,
        "major_count": major_count,
        "minor_count": minor_count,
        "vehicle_number": vehicle_number,  # Pass to template for display
    }

    return render(request, 'vehicle/vehicle_alerts.html', context)