# livetracker/urls.py
from django.urls import path
from . import views

app_name = "livetracker"

urlpatterns = [
    path("", views.all_view, name="all"),  # /livetracker/
    path(
        "api/analytics/<str:registration_number>/",
        views.vehicle_analytics_api,
        name="analytics_api",
    ),  # /livetracker/api/analytics/<id>/
    path(
        "api/geocode/", views.reverse_geocode, name="reverse_geocode"
    ),  # /livetracker/api/geocode/?lat=x&lon=y
    path(
        "api/alerts/", views.get_recent_alerts, name="get_alerts"
    ),  # /livetracker/api/alerts/
    path(
        "api/alerts/<int:alert_id>/seen/", views.mark_alert_seen, name="mark_alert_seen"
    ),  # /livetracker/api/alerts/<id>/seen/
    path(
        "<str:registration_number>/", views.vehicle_view, name="vehicle"
    ),  # /livetracker/<id>
    path("logs/", views.logs_view, name="logs"),  # /livetracker/logs
]
