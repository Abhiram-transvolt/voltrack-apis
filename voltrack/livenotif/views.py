from .utils import push_toast
from django.shortcuts import redirect, render
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required
import json
from .models import EventType, Event, EventLog


def alert_view(request):
    """Legacy alert view - redirects to test page"""
    return redirect("livenotif:test_toasts")


@login_required
def test_simple_api(request):
    """Test the new simple API: livenotif.high(), .medium(), .low()"""
    from . import utils as livenotif
    from datetime import datetime
    
    # Test high priority alerts
    livenotif.high(
        'ALERT-H01',
        'MH18BZ3029 — Engine temperature critical at 125°C near Jhulwania',
        datetime.now().isoformat()
    )
    
    livenotif.high(
        'ALERT-H02',
        'MH18BZ3343 — Unplanned stop for 10+ minutes outside geofence at Vaghode',
        datetime.now().isoformat()
    )
    
    # Test medium priority alerts
    livenotif.medium(
        'ALERT-M01',
        'MH18BZ2648 — SOC reached 100% for 5+ minutes at Jhulwania Charging Point',
        datetime.now().isoformat()
    )
    
    livenotif.medium(
        'ALERT-M02',
        'MH18BZ3201 — Loading dwell exceeded 20 minutes at Loading Area',
        datetime.now().isoformat()
    )
    
    # Test low priority alerts
    livenotif.low(
        'ALERT-L01',
        'MH18BZ3024 — Maintenance reminder: Service due in 500 km',
        datetime.now().isoformat()
    )
    
    livenotif.low(
        'ALERT-L02',
        'MH18BZ2648 — Driver break time recommended after 4 hours continuous driving',
        datetime.now().isoformat()
    )
    
    return JsonResponse({
        'success': True,
        'message': 'Pushed 6 alerts (2 high, 2 medium, 2 low) to screen',
        'details': {
            'high': ['ALERT-H01', 'ALERT-H02'],
            'medium': ['ALERT-M01', 'ALERT-M02'],
            'low': ['ALERT-L01', 'ALERT-L02']
        }
    })


@login_required
@require_http_methods(["GET"])
def get_active_toasts(request):
    """Get all active events for toast display"""
    events = (
        Event.objects.filter(is_active=True)
        .select_related("event_type")
        .order_by("-created_at")
    )

    data = {
        "toasts": [
            {
                "id": event.id,
                "event_id": event.event_type.event_id,
                "title": event.event_type.event_name,
                "message": event.event_type.event_description,
                "severity": event.event_type.severity,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ]
    }

    return JsonResponse(data)


@login_required
@require_http_methods(["POST"])
def log_toast_action(request):
    """Log user action on event (ignore/action)"""
    try:
        data = json.loads(request.body)
        event_id = data.get(
            "toast_id"
        )  # Keep 'toast_id' for backwards compatibility with JS
        action = data.get("action")
        notes = data.get("notes", "")

        event = Event.objects.get(id=event_id)

        # Create log entry
        EventLog.objects.create(
            event=event, user=request.user, action=action, notes=notes
        )

        # Mark event as inactive after user interaction
        event.is_active = False
        event.save()

        return JsonResponse({"success": True})
    except Event.DoesNotExist:
        return JsonResponse({"success": False, "error": "Event not found"}, status=404)
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=400)


@login_required
def test_toasts(request):
    """Test page to display all event types"""
    # Create test event types if they don't exist
    test_event_types = [
    {
        "event_id": "ALERT-201",
        "event_name": "SOC Timeout",
        "event_description": "MH18BZ2648 — SOC reached 100% for more than 5 minutes at Jhulwania Charging Point (Outlined).",
        "severity": "medium",
    },
    {
        "event_id": "ALERT-202",
        "event_name": "SOC Timeout",
        "event_description": "MH18BZ3024 — SOC reached 100% for more than 5 minutes at Jhulwania Charging Point (Outlined).",
        "severity": "medium",
    },
    {
        "event_id": "ALERT-203",
        "event_name": "Unplanned Stop",
        "event_description": "MH18BZ3029 — Unplanned stop outside geofence for more than 10 minutes at Vaghode, Shindkheda Taluka, Dhule, Maharashtra, India (21.15564, 74.85317).",
        "severity": "high",
    },
    {
        "event_id": "ALERT-204",
        "event_name": "Loading Dwell",
        "event_description": "MH18BZ3201 — Loading dwell inside Loading Area exceeded 20 minutes.",
        "severity": "medium",
    },
    {
        "event_id": "ALERT-205",
        "event_name": "Charging Overstay",
        "event_description": "MH18BZ3343 — Charging at Jhulwania Charging Point (Outlined) exceeded 90 minutes (entered 2025-11-28T10:10:14.102352+00:00).",
        "severity": "high",
    },
]


    for event_type_data in test_event_types:
        event_type, created = EventType.objects.get_or_create(
            event_id=event_type_data["event_id"],
            defaults={
                "event_name": event_type_data["event_name"],
                "event_description": event_type_data["event_description"],
                "severity": event_type_data["severity"],
            },
        )

        # Create an active event instance for each type if none exist
        if not Event.objects.filter(event_type=event_type, is_active=True).exists():
            Event.objects.create(event_type=event_type, is_active=True)

    return render(request, "livenotif/test.html")
