"""Main batch processor - orchestrates vehicle record processing.

This module is the entry point for alert generation. It:
1. Loads or creates VehicleState records
2. Delegates all checks to the checks module
3. Handles feed-gap detection for stale vehicles
4. Normalizes and returns generated alerts

All business logic is delegated to livetracker.alertService.checks module.
"""

from typing import Optional, Tuple
from django.utils import timezone
from datetime import timedelta
from django.db import transaction
from livetracker.models import VehicleState, VehicleAlert
from livetracker.alertService.alert_checks import process_vehicle_record
from livetracker.alertService.alert_creation import create_alert_row
from livetracker.alertService.alert_constants import FEED_GAP_SECONDS
import dateutil.parser


@transaction.atomic
def process_batch(records: list) -> list:
    """
    Main batch processor entry point.

    For each record:
    1. Load or create VehicleState
    2. Call checks.process_vehicle_record() to handle all logic
    3. Save updated state

    After batch processing:
    4. Detect feed-gap for vehicles not in this batch

    Args:
        records: List of vehicle records from API

    Returns:
        List of alert dicts for UI consumption
    """
    alerts_generated = []

    for record in records:
        vehicle_id = record.get("vehicle_id")

        # Load or create state
        state, created = VehicleState.objects.get_or_create(
            vehicle_id=vehicle_id,
            defaults={
                "vehicle_no": record.get("vehicle_no"),
                "driver_name": record.get("driver_name"),
                "last_lat": None,
                "last_lon": None,
                "last_soc": None,
                "last_status": None,
                "last_connected": None,
            },
        )

        # Process record: all checks and state updates happen here
        process_vehicle_record(state, record, alerts_generated)

        # Save updated state
        state.save()

    # ===== FEED-GAP DETECTION =====
    # Check for vehicles with stale last_connected timestamps
    threshold_time = timezone.now() - timedelta(seconds=FEED_GAP_SECONDS)
    stale_states = VehicleState.objects.filter(last_connected__lt=threshold_time)

    for state in stale_states:
        gps_loc = (
            f"{state.last_lat},{state.last_lon}"
            if state.last_lat and state.last_lon
            else ""
        )
        last_conn_iso = (
            state.last_connected.isoformat() if state.last_connected else "unknown"
        )
        text = f"[ALERT] {state.vehicle_no}  — Data feed gap. Last connected at {last_conn_iso}"
        a = create_alert_row(
            state.vehicle_id,
            state.vehicle_no,
            state.driver_name,
            gps_loc,
            None,
            state.last_lat,
            state.last_lon,
            state.last_soc,
            "data_feed_gap",
            text,
            context={"last_connected": last_conn_iso},
        )
        alerts_generated.append(a)
        state.last_alert_ts = timezone.now()
        state.save()

    # Normalize alerts: convert VehicleAlert instances to dicts
    normalized_alerts = []
    for item in alerts_generated:
        if isinstance(item, VehicleAlert):
            normalized_alerts.append(model_to_alert_dict(item))
        else:
            normalized_alerts.append(item)

    return normalized_alerts


def model_to_alert_dict(model_obj: VehicleAlert) -> dict:
    """Convert a VehicleAlert model instance to a dict for API responses."""
    return {
        "id": model_obj.id,
        "vehicle_id": model_obj.vehicle_id,
        "vehicle_no": model_obj.vehicle_no,
        "driver_name": model_obj.driver_name,
        "geofence_name": model_obj.geofence_name,
        "lat": model_obj.lat,
        "lon": model_obj.lon,
        "soc": model_obj.soc,
        "alert_type": model_obj.alert_type,
        "text": model_obj.text,
        "created_at": (
            model_obj.created_at.isoformat() if model_obj.created_at else None
        ),
    }
