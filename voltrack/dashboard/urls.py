from django.urls import path
from django.shortcuts import redirect
from . import views
from .views.vehicleMaster import vehicles as vehicle_views
from .views import rbac as rbac_views
from .views.feedback_page import update_feedback_status
from .views.api_vehicle_suggestions import vehicle_number_suggestions, validate_vehicle_number, vehicle_other_projects
from .views.api_vehicle_info import vehicle_info
from .views.administration.active_users import active_users
from .views.administration.action_log import user_action_log
from .views.administration.email_recipients import email_recipients
from .views.administration.project_onboarding import project_onboarding
from .views.administration.manage_users import (
    manage_users,
    toggle_user_active,
    toggle_user_staff,
    toggle_user_superuser,
    set_user_group,
    update_user_profile,
)
from .views.administration.feedback_view import (
    admin_feedback_list,
    admin_update_feedback_status,
    admin_delete_feedback,
    admin_update_feedback_assignee,
)
from .views.administration.manage_group_access import (
    manage_group_access,
    create_group,
    update_group_projects,
    update_group_pages,
    get_group_access,
    duplicate_group,
    delete_group,
)
from .project_routing import build_project_prefixed_path
from .views.utils import set_project

app_name = "dashboard"


def root_redirect(request):
    """Redirect root URL based on authentication status"""
    if request.user.is_authenticated:
        from .project_routing import get_default_project_for_user

        project = getattr(request, "project_code", None) or get_default_project_for_user(
            request.user
        )
        return redirect(build_project_prefixed_path("/dashboard/", project))
    else:
        return redirect("dashboard:login")


urlpatterns = [
    path("", root_redirect, name="root"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("vehicle-dashboard/", views.vehicle_dashboard, name="vehicle_dashboard"),
    path("vehicle-dashboard/api/live/", views.vehicle_dashboard_live_api, name="vehicle_dashboard_live_api"),
    path("vehicle-dashboard/api/extras/", views.vehicle_dashboard_extras_api, name="vehicle_dashboard_extras_api"),
    path("vehicle-dashboard/api/cell-imbal/", views.vehicle_dashboard_cell_imbal_api, name="vehicle_dashboard_cell_imbal_api"),
    path("vehicle-dashboard/api/search/", views.vehicle_dashboard_search_api, name="vehicle_dashboard_search_api"),
    path("vehicle-dashboard/api/global-search/", views.vehicle_dashboard_global_search_api, name="vehicle_dashboard_global_search_api"),
    path("vehicle-dashboard/api/alerts-summary/", views.vehicle_dashboard_alerts_summary_api, name="vehicle_dashboard_alerts_summary_api"),
    path("vehicle-dashboard/api/dtc-summary/", views.vehicle_dashboard_dtc_summary_api, name="vehicle_dashboard_dtc_summary_api"),
    # Live Fleet Alerts (under Tear Sheet)
    path("live-fleet-alerts/", views.live_fleet_alerts, name="live_fleet_alerts"),
    path("live-fleet-alerts/api/", views.live_fleet_alerts_api, name="live_fleet_alerts_api"),
    path("profile/", views.profile, name="profile"),
    path("profile/clear-redis-cache/", views.clear_redis_cache, name="clear_redis_cache"),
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
    # Raw Data Dump (RBAC page 5001)
    path("raw-data-dump/", views.raw_data_dump, name="raw_data_dump"),
    path("raw-data-dump/quota/", views.raw_data_quota, name="raw_data_quota"),
    path("raw-data-dump/export/start/", views.raw_data_export_start, name="raw_data_export_start"),
    path("raw-data-dump/export/status/", views.raw_data_export_status, name="raw_data_export_status"),
    path("raw-data-dump/export/download/", views.raw_data_export_download, name="raw_data_export_download"),
    path("raw-data-dump/live/start/", views.raw_live_data_start, name="raw_live_data_start"),
    path("raw-data-dump/live/status/", views.raw_live_data_status, name="raw_live_data_status"),
    path("raw-data-dump/live/download/", views.raw_live_data_download, name="raw_live_data_download"),
    # Notifications API
    path("api/notifications/", views.get_notifications, name="api_notifications"),
    path(
        "api/notifications/<int:notification_id>/read/",
        views.mark_notification_read,
        name="api_mark_notification_read",
    ),
    path(
        "api/notifications/<int:notification_id>/dismiss/",
        views.dismiss_notification,
        name="api_dismiss_notification",
    ),
    path(
        "api/notifications/mark-all-read/",
        views.mark_all_read,
        name="api_mark_all_read",
    ),
    path(
        "api/notifications/clear-all/",
        views.clear_all_notifications,
        name="api_clear_all_notifications",
    ),
    # Vehicle API
    path("api/vehicle-suggestions/", vehicle_number_suggestions, name="api_vehicle_suggestions"),
    path("api/validate-vehicle-number/", validate_vehicle_number, name="api_validate_vehicle_number"),
    path("api/vehicle-other-projects/", vehicle_other_projects, name="api_vehicle_other_projects"),
    path("api/vehicle-info/", vehicle_info, name="api_vehicle_info"),
    # RBAC - Project Management
   
    
    # Vehicle Master
    path("vehicles/", vehicle_views.vehicle_list, name="vehicle_list"),
    path(
        "vehicles/<str:registration_number>/",
        vehicle_views.vehicle_detail,
        name="vehicle_detail",
    ),
    path(
        "api/vehicle-detail/<str:registration_number>/",
        vehicle_views.vehicle_detail_api,
        name="api_vehicle_detail",
    ),
    path("feedbacklist/", views.view_feedback, name="view_feedback"),
    path(
        "feedback/<int:feedback_id>/update-status/",
        update_feedback_status,
        name="update_feedback_status",
    ),
    # Administration
    path("administration/active-users/", active_users, name="active_users"),
    path("administration/email-recipients/", email_recipients, name="email_recipients"),
    path("administration/onboard-project/", project_onboarding, name="project_onboarding"),
    path("administration/manage-users/", manage_users, name="manage_users"),
    path("administration/manage-users/<int:user_id>/update-profile/", update_user_profile, name="update_user_profile"),
    path("administration/manage-users/<int:user_id>/set-group/", set_user_group, name="set_user_group"),
    path("administration/manage-users/<int:user_id>/toggle-active/", toggle_user_active, name="toggle_user_active"),
    path("administration/manage-users/<int:user_id>/toggle-staff/", toggle_user_staff, name="toggle_user_staff"),
    path("administration/manage-users/<int:user_id>/toggle-superuser/", toggle_user_superuser, name="toggle_user_superuser"),
    path("administration/action-log/user/<int:user_id>/", user_action_log, name="user_action_log"),
    path("administration/manage-group-access/", manage_group_access, name="manage_group_access"),
    path("administration/manage-group-access/create-group/", create_group, name="create_group"),
    path("administration/update-group-projects/<int:group_id>/", update_group_projects, name="update_group_projects"),
    path("administration/update-group-pages/<int:group_id>/", update_group_pages, name="update_group_pages"),
    path("administration/get-group-access/<int:group_id>/", get_group_access, name="get_group_access"),
    path("administration/manage-group-access/<int:group_id>/duplicate/", duplicate_group, name="duplicate_group"),
    path("administration/manage-group-access/<int:group_id>/delete/", delete_group, name="delete_group"),
    path("administration/feedback/", admin_feedback_list, name="admin_feedback_list"),
    path(
        "administration/feedback/<int:feedback_id>/update-status/",
        admin_update_feedback_status,
        name="admin_update_feedback_status",
    ),
    path(
        "administration/feedback/<int:feedback_id>/update-assignee/",
        admin_update_feedback_assignee,
        name="admin_update_feedback_assignee",
    ),
    path(
        "administration/feedback/<int:feedback_id>/delete/",
        admin_delete_feedback,
        name="admin_delete_feedback",
    ),
    path("access-denied/", views.access_denied, name="access_denied"),
    path("set-theme/", views.set_theme, name="set_theme"),
]