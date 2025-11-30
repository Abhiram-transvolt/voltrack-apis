# from django.db import models
# from django.utils import timezone


# class VehicleState(models.Model):
#     vehicle_id = models.TextField(null=True)  # Unique identifier from API
#     vehicle_no = models.TextField(null=True)
#     driver_name = models.TextField(null=True)

#     last_lat = models.FloatField(null=True)
#     last_lon = models.FloatField(null=True)
#     last_soc = models.IntegerField(null=True)
#     last_status = models.TextField(null=True)  # "Moving" / "Stop" / "Charging"
#     last_connected = models.DateTimeField(null=True)

#     # current_geofence = name of geofence we consider vehicle to be INSIDE (after debounce)
#     current_geofence = models.TextField(null=True)
#     # when we became 'inside' current_geofence (timezone-aware)
#     inside_since = models.DateTimeField(null=True)
#     # when we became 'outside' (used for debouncing or gate-out detection)
#     outside_since = models.DateTimeField(null=True)

#     # for detecting long stops outside geofence
#     stop_start_ts = models.DateTimeField(null=True)

#     # for charging dwell detection
#     charging_start_ts = models.DateTimeField(null=True)

#     # for transit: when vehicle left Manawar Out Area (after debounce)
#     last_departure_ts = models.DateTimeField(null=True)
#     last_departure_geofence = models.TextField(null=True)

#     # last time an alert was emitted (optional help)
#     last_alert_ts = models.DateTimeField(null=True)

#     def __str__(self):
#         return f"{self.vehicle_no} ({self.vehicle_id})"


# class VehicleAlert(models.Model):
#     vehicle_id = models.TextField(null=True)  # Added vehicle_id
#     vehicle_no = models.TextField()
#     driver_name = models.TextField(null=True)  # Added driver_name
#     geofence_name = models.TextField(null=True)
#     gps_location = models.TextField(null=True)
#     lat = models.FloatField(null=True)
#     lon = models.FloatField(null=True)
#     soc = models.IntegerField(null=True)
#     alert_type = models.TextField()  # e.g., charging_overrun, unplanned_stop
#     text = models.TextField()
#     priority = models.CharField(
#         max_length=10,
#         choices=[("low", "Low"), ("medium", "Medium"), ("high", "High")],
#         default="medium",
#         help_text="Priority of the alert",
#     )
#     created_at = models.DateTimeField(default=timezone.now)

#     def __str__(self):
#         return f"[{self.alert_type}] {self.vehicle_no} - {self.text[:60]}"
