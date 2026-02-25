from django.urls import path
from django.shortcuts import redirect
from . import views
from .views.vehicleMaster import vehicles as vehicle_views
from .views import rbac as rbac_views
from .views.feedback_page import update_feedback_status
from .views.administration.active_users import active_users
from .views.administration.feedback_view import (
    admin_feedback_list,
    admin_update_feedback_status,
    admin_delete_feedback,
)
from .views.utils import set_project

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
    path("set-project/", set_project, name="set_project"),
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
    # RBAC - Project Management
    path(
        "project/set/<int:project_id>/",
        rbac_views.set_active_project,
        name="set_active_project",
    ),
    path(
        "api/user-projects/",
        rbac_views.get_user_projects,
        name="api_user_projects",
    ),
    # Vehicle Master
    path("vehicles/", vehicle_views.vehicle_list, name="vehicle_list"),
    path(
        "vehicles/<str:registration_number>/",
        vehicle_views.vehicle_detail,
        name="vehicle_detail",
    ),
    path("feedbacklist/", views.view_feedback, name="view_feedback"),
    path(
        "feedback/<int:feedback_id>/update-status/",
        update_feedback_status,
        name="update_feedback_status",
    ),
    # Administration
    path("administration/active-users/", active_users, name="active_users"),
    path("administration/feedback/", admin_feedback_list, name="admin_feedback_list"),
    path(
        "administration/feedback/<int:feedback_id>/update-status/",
        admin_update_feedback_status,
        name="admin_update_feedback_status",
    ),
    path(
        "administration/feedback/<int:feedback_id>/delete/",
        admin_delete_feedback,
        name="admin_delete_feedback",
    ),
]
