from django.urls import path
from django.shortcuts import redirect
from . import views
from .views.vehicleMaster import vehicles as vehicle_views

app_name = "dashboard"


def root_redirect(request):
    """Redirect root URL based on authentication status"""
    if request.user.is_authenticated:
        return redirect("dashboard:dashboard")
    else:
        return redirect("dashboard:login")


urlpatterns = [
    path("", root_redirect, name="root"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("profile/", views.profile, name="profile"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("tos/", views.tos, name="tos"),
    path("privacy/", views.privacy, name="privacy"),
    path(
        "forgot-password/",
        views.forgot_password_request,
        name="forgot_password_request",
    ),
    path(
        "forgot-password/verify/",
        views.forgot_password_verify,
        name="forgot_password_verify",
    ),
    path(
        "change-password/",
        views.change_password_request,
        name="change_password_request",
    ),
    path(
        "change-password/verify/",
        views.change_password_verify,
        name="change_password_verify",
    ),
    path("microsoft/login/", views.microsoft_login, name="ms_login"),
    path("microsoft/callback/", views.microsoft_callback, name="ms_callback"),
    path("revision-history/", views.revision_history, name="revision_history"),
    # Notifications API
    path("api/notifications/", views.get_notifications, name="api_notifications"),
    path(
        "api/notifications/<int:notification_id>/read/",
        views.mark_notification_read,
        name="api_mark_notification_read",
    ),
    path(
        "api/notifications/mark-all-read/",
        views.mark_all_read,
        name="api_mark_all_read",
    ),
    # Vehicle Master
    path("vehicles/", vehicle_views.vehicle_list, name="vehicle_list"),
    path(
        "vehicles/<str:registration_number>/",
        vehicle_views.vehicle_detail,
        name="vehicle_detail",
    ),
]
