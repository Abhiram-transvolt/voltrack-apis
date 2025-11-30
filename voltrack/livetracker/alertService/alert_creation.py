"""Alert manager: encapsulates creation of VehicleAlert rows and notifications.

This module centralises side-effects (DB writes and external notifications)
so the rest of the code can be tested more easily.
"""

import logging
from typing import Optional

import json
import os

from livetracker.models import VehicleAlert
from livetracker.alertService.geocoding_utils import reverse_geocode

logger = logging.getLogger(__name__)

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "alert_templates.json")

# Cache templates after first load
_alert_templates_cache = None


def load_alert_templates():
    global _alert_templates_cache
    if _alert_templates_cache is None:
        with open(TEMPLATE_PATH, "r") as f:
            _alert_templates_cache = json.load(f)
    return _alert_templates_cache


def format_alert_message(alert_type, context):
    templates = load_alert_templates()
    template_info = templates.get(alert_type)
    if not template_info:
        return None, None
    template = template_info["template"]
    priority = template_info.get("priority", "medium")
    try:
        text = template.format(**context)
        return text, priority
    except Exception:
        # If formatting fails (missing keys etc.) return None so caller
        # can fall back to the original text instead of returning a
        # partially-formatted template string.
        logger.debug(
            "Alert template formatting failed for %s with context %s",
            alert_type,
            context,
        )
        return None, priority


def send_telegram_message_safe(text: str):
    try:
        from livetracker.alertService.telegram import send_telegram_message

        send_telegram_message(text)
    except ImportError:
        # Telegram module not available in tests / environments
        logger.debug("telegram notifier not configured - skipping send")
    except Exception:
        logger.exception("Error sending Telegram message")


def create_alert_row(
    vehicle_id: Optional[str],
    vehicle_no: str,
    driver_name: Optional[str],
    gps_location: str,
    geofence_name: Optional[str],
    lat: Optional[float],
    lon: Optional[float],
    soc: Optional[int],
    alert_type: str,
    text: str,
    context: dict = None,
) -> VehicleAlert:
    """Create a VehicleAlert row, enrich text with reverse geocoded address if available, and send a notification.
    Uses alert_templates.json for formatting and priority.
    """
    address = None
    if lat is not None and lon is not None:
        address = reverse_geocode(lat, lon)

    # Build a minimal context from available params so templates that
    # reference common keys (vehicle_no, geofence, lat, lon) still work
    # even when callers don't supply an explicit `context` dict.
    priority = "medium"
    built_context = {
        "vehicle_no": vehicle_id or vehicle_no or "",
        "geofence": geofence_name or "",
        "lat": lat,
        "lon": lon,
    }
    if context:
        built_context.update(context)

    formatted_text, tpl_priority = format_alert_message(alert_type, built_context)
    if tpl_priority:
        priority = tpl_priority
    if formatted_text:
        text = formatted_text

    if address:
        coordinates_str = f"({lat}, {lon})"
        location_text = f"{address} {coordinates_str}"
        if f"{lat},{lon}" in text:
            text = text.replace(f"{lat},{lon}", location_text)
        if gps_location and gps_location in text:
            text = text.replace(gps_location, location_text)

    logger.info(
        "Creating alert: vehicle=%s type=%s geofence=%s priority=%s",
        vehicle_no,
        alert_type,
        geofence_name,
        priority,
    )
    alert = VehicleAlert.objects.create(
        vehicle_id=vehicle_id or "",
        vehicle_no=vehicle_no or "",
        driver_name=driver_name or "",
        gps_location=address or gps_location or "",
        geofence_name=geofence_name,
        lat=lat,
        lon=lon,
        soc=soc,
        alert_type=alert_type,
        text=text,
        priority=priority,
    )

    # Notify (best-effort)
    try:
        send_telegram_message_safe(text)
    except Exception:
        logger.exception("Failed to send notification")

    logger.info(
        "Alert created id=%s vehicle=%s type=%s priority=%s",
        getattr(alert, "id", None),
        vehicle_no,
        alert_type,
        priority,
    )
    return alert
