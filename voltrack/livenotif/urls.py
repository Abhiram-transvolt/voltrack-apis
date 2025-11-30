from django.urls import path
from . import views

app_name = "livenotif"

urlpatterns = [
    path("api/toasts/", views.get_active_toasts, name="get_toasts"),
    path("api/log/", views.log_toast_action, name="log_action"),
    path("test/", views.test_toasts, name="test_toasts"),
    path("test-api/", views.test_simple_api, name="test_simple_api"),
    path("alert/", views.alert_view, name="alert"),
]
