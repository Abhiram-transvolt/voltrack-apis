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


logger = logging.getLogger(__name__)

PROJECTS = ["ULTRATECH", "MBMT", "UMT", "NAGPUR", "VECV", "STAR_CEMENT", "GTI", "JM_BAXI", "JINDAL_STEEL_CEMENT"]

# Only one on-demand refresh in flight per worker process at a time - avoids
# piling up N parallel Twins/SOH/efficiency API fan-outs if several requests
# land in the same empty-cache window.
_refresh_lock = threading.Lock()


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

    return render(request, "dashboard/dashboard.html", context)



def set_theme(request):
    theme = request.POST.get("theme", "light")  # 'dark' or 'light'
    request.session['theme'] = theme
    return JsonResponse({"status": "ok", "theme": theme})    