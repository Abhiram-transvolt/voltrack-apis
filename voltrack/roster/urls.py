# urls.py

from django.urls import path
from . import views

app_name = "roster"

urlpatterns = [
    path("", views.assignment_page, name="assignment_page"),
    path("drivers/", views.driver_master_page, name="driver_master_page"),
    path("transport/", views.transport_master_page, name="transport_master_page"),
    # Driver management
    path("drivers/<int:driver_id>/edit/", views.driver_edit, name="driver_edit"),
    path(
        "drivers/<int:driver_id>/toggle/",
        views.driver_toggle_active,
        name="driver_toggle_active",
    ),
    # Autocomplete endpoints
    path("autocomplete/horse/", views.autocomplete_horse, name="autocomplete_horse"),
    path(
        "autocomplete/trolley/", views.autocomplete_trolley, name="autocomplete_trolley"
    ),
    path("autocomplete/driver/", views.autocomplete_driver, name="autocomplete_driver"),
]
