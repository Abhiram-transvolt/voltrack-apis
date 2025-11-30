"""
LiveNotif Alert System - Simple API for pushing real-time alerts

Usage:
    from livenotif import utils as livenotif
    
    # High priority alert
    livenotif.high('ALERT-001', 'Engine Overheat', '2025-11-29T10:30:00')
    
    # Medium priority alert
    livenotif.medium('ALERT-002', 'Battery Low', '2025-11-29T10:35:00')
    
    # Low priority alert
    livenotif.low('ALERT-003', 'Maintenance Due', '2025-11-29T10:40:00')
"""

from .models import EventType, Event
from datetime import datetime


# ===================================================
# PUBLIC API - Simple Alert Functions
# ===================================================

def high(alert_code, content, timestamp=None):
    """
    Push a HIGH priority alert to screen
    
    Args:
        alert_code (str): Unique alert identifier (e.g., 'ALERT-001', 'SOC-TIMEOUT-01')
        content (str): Alert message content
        timestamp (str, optional): ISO timestamp or datetime object. Defaults to now.
    
    Returns:
        Event: Created event instance
        
    Example:
        livenotif.high('ALERT-001', 'MH18BZ3029 — Engine temperature critical at 125°C')
    """
    return _push_alert(alert_code, content, 'high', timestamp)


def medium(alert_code, content, timestamp=None):
    """
    Push a MEDIUM priority alert to screen
    
    Args:
        alert_code (str): Unique alert identifier (e.g., 'ALERT-002', 'BATTERY-LOW-01')
        content (str): Alert message content
        timestamp (str, optional): ISO timestamp or datetime object. Defaults to now.
    
    Returns:
        Event: Created event instance
        
    Example:
        livenotif.medium('ALERT-002', 'MH18BZ3024 — SOC reached 100% for 5+ minutes')
    """
    return _push_alert(alert_code, content, 'medium', timestamp)


def low(alert_code, content, timestamp=None):
    """
    Push a LOW priority alert to screen
    
    Args:
        alert_code (str): Unique alert identifier (e.g., 'ALERT-003', 'MAINTENANCE-01')
        content (str): Alert message content
        timestamp (str, optional): ISO timestamp or datetime object. Defaults to now.
    
    Returns:
        Event: Created event instance
        
    Example:
        livenotif.low('ALERT-003', 'MH18BZ3201 — Scheduled maintenance reminder')
    """
    return _push_alert(alert_code, content, 'low', timestamp)


# ===================================================
# INTERNAL HELPER FUNCTION
# ===================================================

def _push_alert(alert_code, content, severity, timestamp=None):
    """
    Internal function to push alerts with specified severity
    
    Args:
        alert_code (str): Alert identifier
        content (str): Alert content
        severity (str): 'high', 'medium', or 'low'
        timestamp (str/datetime, optional): Alert timestamp
    
    Returns:
        Event: Created event instance
    """
    # Parse timestamp
    if timestamp is None:
        alert_time = datetime.now()
    elif isinstance(timestamp, str):
        try:
            alert_time = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        except ValueError:
            alert_time = datetime.now()
    else:
        alert_time = timestamp
    
    # Extract title from content (first part before —)
    if '—' in content:
        title_parts = content.split('—', 1)
        title = title_parts[0].strip()
        description = content
    else:
        title = alert_code
        description = content
    
    # Get or create event type
    event_type, created = EventType.objects.get_or_create(
        event_id=alert_code,
        defaults={
            'event_name': title,
            'event_description': description,
            'severity': severity,
        }
    )
    
    # Update event type if it already exists
    if not created:
        event_type.event_name = title
        event_type.event_description = description
        event_type.severity = severity
        event_type.save()
    
    # Create active event instance
    event = Event.objects.create(
        event_type=event_type,
        is_active=True
    )
    
    return event


# ===================================================
# LEGACY SUPPORT (Keep for backward compatibility)
# ===================================================

def push_toast(title, message, severity="normal", icon="ℹ️", event_id=None):
    """
    Create and trigger an event/toast notification

    Args:
        title: Event name/title
        message: Event description
        severity: 'high', 'medium', or 'normal'
        icon: Emoji or icon character
        event_id: Optional custom event ID (e.g., 'EVT-104'). If not provided, auto-generates one.

    Returns:
        Event instance
    """
    # Auto-generate event_id if not provided
    if not event_id:
        # Get the highest event number and increment
        last_event = (
            EventType.objects.filter(event_id__startswith="EVT-")
            .order_by("-event_id")
            .first()
        )
        if last_event:
            try:
                last_num = int(last_event.event_id.split("-")[1])
                event_id = f"EVT-{last_num + 1:03d}"
            except (ValueError, IndexError):
                event_id = "EVT-001"
        else:
            event_id = "EVT-001"

    # Get or create the event type
    event_type, created = EventType.objects.get_or_create(
        event_id=event_id,
        defaults={
            "event_name": title,
            "event_description": message,
            "severity": severity,
            "icon": icon,
        },
    )

    # If event type already exists, update it
    if not created:
        event_type.event_name = title
        event_type.event_description = message
        event_type.severity = severity
        event_type.icon = icon
        event_type.save()

    # Create a new event instance
    event = Event.objects.create(event_type=event_type, is_active=True)

    return event


def create_event_type(
    event_id, event_name, event_description, severity="normal", icon="ℹ️"
):
    """
    Create a reusable event type definition

    Args:
        event_id: Unique event ID (e.g., 'EVT-101')
        event_name: Name of the event
        event_description: Detailed description
        severity: 'high', 'medium', or 'normal'
        icon: Emoji or icon character

    Returns:
        EventType instance
    """
    event_type, created = EventType.objects.get_or_create(
        event_id=event_id,
        defaults={
            "event_name": event_name,
            "event_description": event_description,
            "severity": severity,
            "icon": icon,
        },
    )
    return event_type


def trigger_event(event_id):
    """
    Trigger an event instance from an existing event type

    Args:
        event_id: The event_id of an existing EventType (e.g., 'EVT-101')

    Returns:
        Event instance or None if EventType doesn't exist
    """
    try:
        event_type = EventType.objects.get(event_id=event_id)
        event = Event.objects.create(event_type=event_type, is_active=True)
        return event
    except EventType.DoesNotExist:
        return None
