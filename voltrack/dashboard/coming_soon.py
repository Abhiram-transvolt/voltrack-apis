"""Pages that can be marked "Coming soon" for one project, and the middleware that enforces it."""
from django.http import JsonResponse
from django.shortcuts import render

from dashboard import spv_registry as reg

MESSAGE = "Coming soon for this project."


def _page(label, namespace, pages, others=""):
    """``pages`` render the Coming soon screen; ``others`` (data and downloads) answer with an error."""
    return label, {(namespace, name) for name in pages.split()}, {(namespace, name) for name in others.split()}


PAGES = {
    "vehicle_dashboard": _page("Vehicle Dashboard", "dashboard", "vehicle_dashboard",
                               "vehicle_dashboard_live_api vehicle_dashboard_extras_api vehicle_dashboard_cell_imbal_api "
                               "vehicle_dashboard_alerts_summary_api vehicle_dashboard_dtc_summary_api"),
    "live_alerts": _page("Live Fleet Alerts", "dashboard", "live_fleet_alerts", "live_fleet_alerts_api"),
    "live_tracker": _page("Live Tracker", "livetracker", "all"),
    "global_tracker": _page("Global Tracker", "globaltracker", "dashboard"),
    "timestamps": _page("Vehicle Timestamps", "vehicle", "vehicle_timestamps"),
    "fleet_mileage": _page("Fleet Mileage", "battery", "fleet_mileage"),
    "energy": _page("Energy Consumption", "battery", "energy_consumption energy_comparison",
                    "energy_consumption_api energy_comparison_api"),
    "soh": _page("Battery Health (SOH)", "battery", "health_overview health_drilldown",
                 "fleet_soh_trend_60d_api vehicle_soh_history_api fleet_soh_lifetime_api fleet_soh_degradation_api"),
    "temp_soc": _page("Temperature & SOC vs Time", "battery", "temp_vs_soc battery_temp_vs_soc",
                      "battery_temp_vs_soc_api"),
    "motor_temp_time": _page("Motor Temperature vs Time", "vehicle", "motor_temp_vs_time", "motor_temp_vs_time_api"),
    "motor_temp_fleet": _page("Fleet Motor Temperature", "vehicle", "vehicle_fleet_high_motor_temperature"),
    "high_temp": _page("High Temperature", "vehicle", "vehicle_fleet_high_temperature",
                       "vehicle_live_high_temp_api vehicle_live_obd_high_temp_api vehicle_temp_history_api"),
    "high_temp_events": _page("High Temperature Events report", "reports", "high_temperature_events_report",
                              "high_temperature_events_download_csv"),
    "temp_diff": _page("Temperature Differential report", "reports", "temperature_differential_report",
                       "temperature_fullday_api"),
    "voltage_diff": _page("Voltage Differential report", "reports", "voltage_differential_report",
                          "voltage_fullday_api"),
    "min_max_voltage": _page("Min / Max Voltage", "vehicle", "vehicle_min_max_voltage",
                             "vehicle_voltage_diff_api vehicle_voltage_timeseries_api"),
    "pack_soc": _page("Pack SOC Imbalance", "battery", "pack_soc_imbalance",
                      "pack_soc_imbalance_api pack_soc_imbalance_live_api"),
    "pack_voltage": _page("Pack Voltage Imbalance", "battery", "pack_voltage_imbalance",
                          "pack_voltage_imbalance_api pack_voltage_imbalance_live_api"),
    "low_soc": _page("Low SOC report", "reports", "low_soc_report", "low_soc_live_api low_soc_live_obd_api"),
    "soc_jumps_report": _page("SOC Jumps & Drops report", "reports", "soc_jumps_drops_report",
                              "soc_jumps_drops_export"),
    "soc_jumps": _page("SOC Jumps & Drops (battery menu)", "vehicle", "vehicle_soc_jumps_and_drops"),
    "speed_violations": _page("Speed Violations", "reports", "speed_violation_report", "speed_violation_live_api"),
    "speed_time": _page("Speed vs Time report", "reports", "speed_vs_time_report", "speed_vs_time_report_api"),
    "dtc": _page("DTC Alerts and Guide", "vehicle", "vehicle_alerts dtc_guide",
                 "vehicle_alerts_next_page vehicle_alerts_search vehicle_alerts_events vehicle_alerts_summary_data "
                 "vehicle_alerts_export_start dtc_guide_catalogue dtc_guide_fleet"),
    "low_soc_alarms": _page("Low SOC alarms", "alarms", "low_soc_alarms"),
    "high_temp_alarms": _page("High Temperature alarms", "alarms", "high_temp_alarms"),
    "voltage_alarms": _page("Over / Under Voltage alarms", "alarms", "over_under_voltage_alarms"),
}


def labels():
    return [(key, label) for key, (label, _, _) in PAGES.items()]


def is_coming_soon(project, key):
    config = reg.config_for(project)
    return bool(config) and key in config.coming_soon


class ComingSoonMiddleware:
    """Runs after the access checks, so only people who may open the page see "Coming soon"."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if not match or not request.user.is_authenticated:
            return None
        project = getattr(request, "project_code", None) or request.session.get("selected_project")
        config = reg.config_for(project)
        if not config or not config.coming_soon:
            return None
        view = ((match.namespaces or [None])[-1], match.url_name)
        for key in config.coming_soon:
            label, pages, others = PAGES.get(key, ("", set(), set()))
            if view in pages:
                return render(request, "dashboard/coming_soon.html",
                              {"page_label": label, "spv_label": reg.display_title(project)})
            if view in others:
                return JsonResponse({"error": MESSAGE, "coming_soon": True}, status=403)
        return None
