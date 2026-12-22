import threading

from django.core.cache import cache
from django.shortcuts import render
from django.contrib.auth.decorators import login_required
import logging
from django.http import JsonResponse
from ..services.dashboard_cache_service import (
    refresh_dashboard_cache,
    get_cached_dashboard_kpis,
    format_display_ts,
    TOTAL_VEHICLE_COUNTS,
)
from dashboard.spv_registry import derived, SPV_REGISTRY, display_title, has_feature, home_order
from dashboard.project_routing import project_to_slug


logger = logging.getLogger(__name__)

PROJECTS = derived(lambda: home_order())

# Only one on-demand refresh in flight per worker process at a time - avoids
# piling up N parallel Twins/SOH/efficiency API fan-outs if several requests
# land in the same empty-cache window.
_refresh_lock = threading.Lock()


def project_cards(context):
    """One entry per project for the home page, built from the registry and the cached KPIs."""
    stale = context.get("stale_since") or {}
    cards = []
    for spv in home_order():
        config = SPV_REGISTRY[spv]

        def value(field):
            return (context.get(field) or {}).get(spv)

        def stale_at(field):
            return (stale.get(field) or {}).get(spv)

        cards.append({
            "key": spv,
            "slug": project_to_slug(spv),
            "title": display_title(spv),
            "side_label": config.side_label or spv.replace("_", " "),
            "color": config.color,
            "has_soh": has_feature(spv, "soh") and "soh" not in config.coming_soon,
            "has_temperature": config.temperature_reported,
            "soon": {page: True for page in config.coming_soon},
            "active": value("active_vehicle_counts"),
            "total": value("total_vehicle_counts"),
            "soh": value("average_soh_values"),
            "efficiency": value("average_efficiency_values"),
            "temperature": value("project_temperatures") or {},
            "stale_active": stale_at("active_vehicle_counts"),
            "stale_soh": stale_at("average_soh_values"),
            "stale_efficiency": stale_at("average_efficiency_values"),
            "stale_temperature": stale_at("project_temperatures"),
        })
    return cards


@login_required
def dashboard(request):
    # Falls back to the last-known-good backup if the live key has expired, so a
    # missed refresh window shows the previous KPI values rather than N/A.
    context = get_cached_dashboard_kpis()

    # LocMem cache is process-local; data warmed via management command may not
    # exist in the running web worker process. Warm on-demand in this process -
    # but in the *background*, never inline in the request. The refresh fans
    # out parallel calls per project x vendor and can take well over gunicorn's
    # --timeout 120, which used to kill the worker mid-request and surface as a
    # 504. Kick it off and render immediately with whatever's available (falls
    # through to the zero/N/A context below on a true cold cache); the next
    # request picks up the freshly warmed cache once the thread finishes.
    if not context and _refresh_lock.acquire(blocking=False):
        def _background_refresh():
            try:
                refresh_dashboard_cache()
            except Exception as exc:
                logger.warning(f"On-demand dashboard cache refresh failed: {exc}")
            finally:
                _refresh_lock.release()

        threading.Thread(target=_background_refresh, daemon=True).start()

    # Zeros render as N/A — only reachable when nothing has ever been cached.
    if not context:
        context = {
            "active_vehicle_counts": {p: 0 for p in PROJECTS},
            "total_vehicle_counts": TOTAL_VEHICLE_COUNTS,
            "average_soh_values": {p: 0 for p in PROJECTS},
            "average_efficiency_values": {p: 0 for p in PROJECTS},
            "fleet_average_temperature": 0,
            "project_temperatures": {p: {"avg": 0, "max": 0} for p in PROJECTS},
            "temperature_date": None,
            "last_updated": None
        }
    # Header stamp. Derived here rather than stored in the payload so that
    # entries cached before this existed still render it.
    context = dict(context)
    context["last_updated_display"] = format_display_ts(context.get("last_updated"))
    context["stale_count"] = len(context.get("stale_fields") or [])
    context["project_cards"] = project_cards(context)

    return render(request, "dashboard/dashboard.html", context)



def set_theme(request):
    theme = request.POST.get("theme", "light")  # 'dark' or 'light'
    request.session['theme'] = theme
    return JsonResponse({"status": "ok", "theme": theme})    