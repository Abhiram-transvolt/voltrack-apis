"""
RBAC page registry.

Maps a resolved view -- identified by ``(namespace, url_name)`` -- to the RBAC
``Page.code`` that governs it.  This is the single source of truth the
middleware uses to enforce *page-level* access, mirroring the ``code in
user_page_codes`` checks that the sidebar template already performs so that a
user can never reach a page by typing its URL when the corresponding menu entry
is hidden from them.

Rules of the road
-----------------
* Every project-scoped page that the sidebar gates behind ``'<code>' in
  user_page_codes`` MUST appear in ``PAGE_CODE_BY_VIEW`` with that same code.
* API / partial / download endpoints that belong to a page are mapped to the
  *same* code as their parent page -- they expose the same data.
* Views that the sidebar shows to everyone with the project (no code gate) or
  that are not really "pages" (profile, access-denied, project switcher, ...)
  go in ``PAGE_RBAC_ALLOWLIST`` -- project access is still enforced, page
  access is not.
* Superuser-only maintenance screens go in ``SUPERUSER_ONLY_VIEWS``.
* Anything project-scoped that is *not* listed here is unknown.  With
  ``RBAC_STRICT_PAGE_ENFORCEMENT`` disabled (default) it is allowed but logged
  as a warning so gaps surface; enable the flag to deny by default.
"""

# ---------------------------------------------------------------------------
# (namespace, url_name) -> Page.code
# ---------------------------------------------------------------------------
PAGE_CODE_BY_VIEW = {
    # -- Dashboard (101) / Tear Sheet (102) / Live Fleet Alerts (103) ---------
    ("dashboard", "dashboard"): "101",
    ("dashboard", "vehicle_dashboard"): "102",
    ("dashboard", "vehicle_dashboard_live_api"): "102",
    ("dashboard", "vehicle_dashboard_extras_api"): "102",
    ("dashboard", "vehicle_dashboard_cell_imbal_api"): "102",
    ("dashboard", "vehicle_dashboard_search_api"): "102",
    ("dashboard", "vehicle_dashboard_global_search_api"): "102",
    ("dashboard", "vehicle_dashboard_alerts_summary_api"): "102",
    ("dashboard", "vehicle_dashboard_dtc_summary_api"): "102",
    ("dashboard", "live_fleet_alerts"): "103",
    ("dashboard", "live_fleet_alerts_api"): "103",

    # -- Feedback / revision history / vehicle-type master -------------------
    ("dashboard", "view_feedback"): "1001",
    ("dashboard", "update_feedback_status"): "1001",
    ("dashboard", "revision_history"): "1002",
    # -- Raw Data Dump (code 5001) -----------------------------------------
    ("dashboard", "raw_data_dump"): "5001",
    ("dashboard", "raw_data_quota"): "5001",
    ("dashboard", "raw_data_export_start"): "5001",
    ("dashboard", "raw_data_export_status"): "5001",
    ("dashboard", "raw_data_export_download"): "5001",
    ("dashboard", "raw_live_data_start"): "5001",
    ("dashboard", "raw_live_data_status"): "5001",
    ("dashboard", "raw_live_data_download"): "5001",

    ("dashboard", "vehicle_list"): "901",
    ("dashboard", "vehicle_detail"): "901",
    ("dashboard", "api_vehicle_detail"): "901",

    # -- ML / predictive models (code 3001, ULTRATECH) ---------------------

    # -- Administration (superuser + code) -------------------------------------
    ("dashboard", "active_users"): "2001",
    ("dashboard", "manage_users"): "2002",
    ("dashboard", "update_user_profile"): "2002",
    ("dashboard", "set_user_group"): "2002",
    ("dashboard", "toggle_user_active"): "2002",
    ("dashboard", "toggle_user_staff"): "2002",
    ("dashboard", "toggle_user_superuser"): "2002",
    ("dashboard", "user_action_log"): "2002",
    ("dashboard", "admin_feedback_list"): "2003",
    ("dashboard", "admin_update_feedback_status"): "2003",
    ("dashboard", "admin_update_feedback_assignee"): "2003",
    ("dashboard", "admin_delete_feedback"): "2003",
    ("dashboard", "manage_group_access"): "2004",
    ("dashboard", "create_group"): "2004",
    ("dashboard", "update_group_projects"): "2004",
    ("dashboard", "update_group_pages"): "2004",
    ("dashboard", "get_group_access"): "2004",
    ("dashboard", "duplicate_group"): "2004",
    ("dashboard", "delete_group"): "2004",

    # -- Battery (codes 201/202/203/206) -------------------------------------
    ("battery", "health_overview"): "201",
    ("battery", "health_drilldown"): "201",
    ("battery", "fleet_soh_trend_60d_api"): "201",
    ("battery", "vehicle_soh_history_api"): "201",
    ("battery", "fleet_soh_lifetime_api"): "201",
    ("battery", "fleet_soh_degradation_api"): "201",
    ("battery", "energy_consumption"): "202",
    ("battery", "energy_consumption_api"): "202",
    ("battery", "energy_comparison"): "202",
    ("battery", "energy_comparison_api"): "202",
    ("battery", "fleet_mileage"): "203",
    ("battery", "temp_vs_soc"): "206",
    ("battery", "battery_temp_vs_soc"): "206",
    ("battery", "battery_temp_vs_soc_api"): "206",
    ("battery", "charger_master_list"): "4001",

    # -- Vehicle app --------------------------------------------------------
    ("vehicle", "vehicle_alerts"): "301",
    ("vehicle", "vehicle_alerts_next_page"): "301",
    ("vehicle", "vehicle_alerts_search"): "301",
    ("vehicle", "vehicle_alerts_events"): "301",
    ("vehicle", "vehicle_alerts_summary_data"): "301",
    ("vehicle", "vehicle_alerts_export_start"): "301",
    ("vehicle", "vehicle_alerts_export_status"): "301",
    ("vehicle", "vehicle_alerts_export_download"): "301",
    # DTC Resolution Guide (311): the page and the two data endpoints it loads
    ("vehicle", "dtc_guide"): "311",
    ("vehicle", "dtc_guide_catalogue"): "311",
    ("vehicle", "dtc_guide_fleet"): "311",
    ("vehicle", "vehicle_all_alerts"): "307",
    ("vehicle", "vehicle_fleet_high_temperature"): "302",
    ("vehicle", "vehicle_live_high_temp_api"): "302",
    ("vehicle", "vehicle_live_obd_high_temp_api"): "302",
    ("vehicle", "vehicle_temp_history_api"): "302",
    ("vehicle", "vehicle_soc_jumps_and_drops"): "303",
    ("vehicle", "vehicle_min_max_voltage"): "304",
    ("vehicle", "vehicle_voltage_diff_api"): "304",
    ("vehicle", "vehicle_voltage_timeseries_api"): "304",
    ("vehicle", "vehicle_timestamps"): "308",
    ("vehicle", "motor_temp_vs_time"): "309",
    ("vehicle", "motor_temp_vs_time_api"): "309",
    ("vehicle", "vehicle_fleet_high_motor_temperature"): "310",
    ("vehicle", "battery_intervention_logs"): "207",
    ("vehicle", "battery_intervention_logs_download_csv"): "207",
    ("vehicle", "battery_intervention_log_create"): "207",
    ("vehicle", "battery_intervention_log_update"): "207",
    ("vehicle", "battery_intervention_log_delete"): "207",
    ("vehicle", "battery_intervention_log_attachments"): "207",
    ("vehicle", "battery_intervention_log_details_api"): "207",
    ("vehicle", "battery_intervention_first_notice_create"): "207",
    ("vehicle", "battery_intervention_first_notice_update"): "207",
    ("vehicle", "battery_intervention_wizard_data"): "207",
    ("vehicle", "battery_intervention_suggestions"): "207",
    ("vehicle", "battery_intervention_resolve"): "207",
    ("vehicle", "battery_intervention_acknowledge"): "207",
    ("vehicle", "battery_intervention_capa_delete"): "207",
    ("vehicle", "battery_intervention_external_team"): "207",
    ("vehicle", "battery_intervention_work_log_add"): "207",
    ("vehicle", "battery_intervention_work_log_delete"): "207",
    ("vehicle", "battery_intervention_field_suggestions"): "207",
    ("vehicle", "battery_intervention_rca_update"): "207",
    ("vehicle", "battery_intervention_intervention_update"): "207",
    ("vehicle", "battery_intervention_risk_assessment_save"): "207",
    ("vehicle", "battery_intervention_capa_save"): "207",
    ("vehicle", "battery_intervention_lessons_save"): "207",
    ("vehicle", "battery_intervention_add_resolver"): "207",
    ("vehicle", "vehicle_master"): "4002",
    ("vehicle", "vehicle_master_table_partial"): "4002",
    ("vehicle", "vehicle_tear_sheet"): "102",

    # -- Reports (codes 401-411) -----------------------------------------------
    ("roster", "active_drivers_report"): "401",
    ("roster", "active_vehicles_report"): "402",
    ("roster", "timebox_delay_reasons_report"): "403",
    ("reports", "speed_violation_report"): "404",
    ("reports", "speed_violation_live_api"): "404",
    ("reports", "speed_vs_time_report"): "404",
    ("reports", "speed_vs_time_report_api"): "404",
    ("reports", "low_soc_report"): "405",
    ("reports", "low_soc_live_api"): "405",
    ("reports", "low_soc_live_obd_api"): "405",
    ("reports", "soc_jumps_drops_report"): "406",
    ("reports", "soc_jumps_drops_export"): "406",
    ("reports", "temperature_differential_report"): "407",
    ("reports", "temperature_fullday_api"): "407",
    ("reports", "high_temperature_events_report"): "408",
    ("reports", "high_temperature_events_download_csv"): "408",
    ("reports", "voltage_differential_report"): "409",
    ("reports", "voltage_fullday_api"): "409",
    ("reports", "battery_intervention_report"): "411",
    ("reports", "report_export_start"): "411",
    ("reports", "report_export_status"): "411",
    ("reports", "report_export_download"): "411",
    ("reports", "battery_intervention_vehicle_api"): "411",
    ("reports", "battery_intervention_drilldown_api"): "411",
    ("reports", "battery_intervention_bulk_status_update"): "411",
    ("reports", "battery_intervention_logs_partial"): "411",

    # -- Alarms / Notifications (codes 1101-1103) -------------------------------
    ("alarms", "low_soc_alarms"): "1101",
    ("alarms", "high_temp_alarms"): "1102",
    ("alarms", "over_under_voltage_alarms"): "1103",

    # -- External trackers / MIS / roster (codes 501/601/701/801) ------------
    ("livetracker", "all"): "501",
    ("livetracker", "timebox"): "601",
    ("globaltracker", "dashboard"): "501",
    ("mis", "dashboard"): "701",
    ("roster", "assignment_page"): "801",
}

# ---------------------------------------------------------------------------
# Project-scoped views that require project access only (no page-code gate),
# matching sidebar entries that are shown to everyone with the project.
# ---------------------------------------------------------------------------
PAGE_RBAC_ALLOWLIST = {
    ("dashboard", "project_onboarding"),   # superuser only, see SUPERUSER_ONLY_VIEWS
    # Always-available dashboard chrome
    ("dashboard", "profile"),
    ("dashboard", "clear_redis_cache"),
    ("dashboard", "access_denied"),
    ("dashboard", "set_theme"),
    ("dashboard", "api_notifications"),
    ("dashboard", "api_mark_notification_read"),
    ("dashboard", "api_dismiss_notification"),
    ("dashboard", "api_mark_all_read"),
    ("dashboard", "api_clear_all_notifications"),
    ("dashboard", "api_vehicle_suggestions"),
    ("dashboard", "api_validate_vehicle_number"),
    ("dashboard", "api_vehicle_other_projects"),
    ("dashboard", "api_vehicle_info"),

    # Battery pack dashboards -- sidebar shows these with no code gate
    ("battery", "pack_voltage_imbalance"),
    ("battery", "pack_voltage_imbalance_api"),
    ("battery", "pack_voltage_imbalance_live_api"),
    ("battery", "pack_soc_imbalance"),
    ("battery", "pack_soc_imbalance_api"),
    ("battery", "pack_soc_imbalance_live_api"),

    # livenotif toast/alert polling (also excluded by path, kept explicit)
    ("livenotif", "get_toasts"),
    ("livenotif", "get_latest_alerts"),
    ("livenotif", "log_action"),
}

# ---------------------------------------------------------------------------
# Views that must never be reachable by a non-superuser, regardless of group.
# ---------------------------------------------------------------------------
SUPERUSER_ONLY_VIEWS = {
    ("battery", "battery_master_list"),
    ("battery", "swap_history_list"),
    ("dashboard", "project_onboarding"),
}

# Administration-section page codes. Reaching any of these requires BOTH
# ``is_superuser`` AND the group grant -- there is no superuser page-code bypass
# here, mirroring the sidebar's ``{% if user.is_superuser and '2001' ... %}``.
ADMIN_SECTION_PAGE_CODES = frozenset({"2001", "2002", "2003", "2004"})


def resolve_page_code(namespace, url_name):
    """Return the ``Page.code`` governing ``(namespace, url_name)`` or ``None``."""
    return PAGE_CODE_BY_VIEW.get((namespace, url_name))


def is_page_rbac_allowlisted(namespace, url_name):
    return (namespace, url_name) in PAGE_RBAC_ALLOWLIST


def is_superuser_only_view(namespace, url_name):
    return (namespace, url_name) in SUPERUSER_ONLY_VIEWS


def page_code_requires_superuser(page_code):
    """True if this page needs superadmin status on top of the group grant."""
    return page_code in ADMIN_SECTION_PAGE_CODES
