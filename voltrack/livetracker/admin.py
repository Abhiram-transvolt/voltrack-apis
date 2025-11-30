from django.contrib import admin
from .models import VehicleState, VehicleAlert


@admin.register(VehicleState)
class VehicleStateAdmin(admin.ModelAdmin):
    list_display = [
        "vehicle_no",
        "vehicle_id",
        "driver_name",
        "last_status",
        "current_geofence",
        "last_soc",
        "last_connected",
    ]
    list_filter = ["last_status", "current_geofence", "last_connected"]
    search_fields = ["vehicle_no", "vehicle_id", "driver_name"]
    readonly_fields = [
        "vehicle_id",
        "vehicle_no",
        "driver_name",
        "last_lat",
        "last_lon",
        "last_soc",
        "last_status",
        "last_connected",
        "current_geofence",
        "inside_since",
        "outside_since",
        "stop_start_ts",
        "charging_start_ts",
        "last_departure_ts",
        "last_departure_geofence",
        "last_alert_ts",
    ]
    ordering = ["-last_connected"]

    fieldsets = (
        (
            "Vehicle Information",
            {"fields": ("vehicle_id", "vehicle_no", "driver_name")},
        ),
        (
            "Location & Status",
            {
                "fields": (
                    "last_lat",
                    "last_lon",
                    "last_soc",
                    "last_status",
                    "last_connected",
                )
            },
        ),
        (
            "Geofence Data",
            {"fields": ("current_geofence", "inside_since", "outside_since")},
        ),
        (
            "Tracking Timestamps",
            {
                "fields": (
                    "stop_start_ts",
                    "charging_start_ts",
                    "last_departure_ts",
                    "last_departure_geofence",
                    "last_alert_ts",
                ),
                "classes": ("collapse",),
            },
        ),
    )


@admin.register(VehicleAlert)
class VehicleAlertAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "vehicle_no",
        "alert_type",
        "geofence_name",
        "soc",
        "created_at",
        "short_text",
    ]
    list_filter = ["alert_type", "geofence_name", "created_at"]
    search_fields = ["vehicle_no", "vehicle_id", "driver_name", "text"]
    readonly_fields = [
        "vehicle_id",
        "vehicle_no",
        "driver_name",
        "geofence_name",
        "gps_location",
        "lat",
        "lon",
        "soc",
        "alert_type",
        "text",
        "created_at",
    ]
    ordering = ["-created_at"]
    date_hierarchy = "created_at"

    fieldsets = (
        (
            "Vehicle Information",
            {"fields": ("vehicle_id", "vehicle_no", "driver_name")},
        ),
        ("Alert Details", {"fields": ("alert_type", "text", "created_at")}),
        (
            "Location Data",
            {"fields": ("geofence_name", "gps_location", "lat", "lon", "soc")},
        ),
    )

    def short_text(self, obj):
        """Display shortened alert text"""
        return obj.text[:60] + "..." if len(obj.text) > 60 else obj.text

    short_text.short_description = "Alert Text"

    actions = ["delete_selected"]

    def has_add_permission(self, request):
        """Prevent manual creation of alerts"""
        return False

    def has_change_permission(self, request, obj=None):
        """Make alerts read-only"""
        return False
