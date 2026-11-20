from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db.models import Q
from django.http import JsonResponse
from django.template.loader import render_to_string

from dashboard.models.vehicleTypeMaster.vehicleMaster import Vehicle
from dashboard.vehicle_master_export import vehicle_master_csv_response


def _filtered_vehicles(search):
    vehicles = Vehicle.objects.select_related("model__vendor").order_by(
        "project_name", "registration_number"
    )

    if search:
        vehicles = vehicles.filter(
            Q(registration_number__icontains=search)
            | Q(chassis_number__icontains=search)
            | Q(project_name__icontains=search)
            | Q(company_name__icontains=search)
            | Q(location__icontains=search)
            | Q(depot__icontains=search)
            | Q(vehicle_type__icontains=search)
            | Q(battery_type__icontains=search)
            | Q(mac_id__icontains=search)
        )
    return vehicles


def _vehicle_master_context(request):
    search = request.GET.get("q", "").strip()
    page = request.GET.get("page", 1)

    vehicles = _filtered_vehicles(search)

    total_count = vehicles.count()

    # Pagination
    paginator = Paginator(vehicles, 20)  # 20 vehicles per page
    try:
        page_obj = paginator.page(page)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    return {
        "vehicles": page_obj.object_list,
        "page_obj": page_obj,
        "search": search,
        "total_count": total_count,
    }


@login_required
def vehicle_master(request):
    # Download: every vehicle matching the search, not just the page on screen.
    if request.GET.get("export") == "csv":
        return vehicle_master_csv_response(_filtered_vehicles(request.GET.get("q", "").strip()), "all_depots")
    context = _vehicle_master_context(request)
    return render(request, "vehicle/masters/vehicle_masters.html", context)


@login_required
def vehicle_master_table_partial(request):
    """AJAX endpoint powering live search/pagination without a full page
    reload — returns the rendered table+pagination partial plus the header
    stat counts so the caller can patch the DOM in place."""
    context = _vehicle_master_context(request)
    table_html = render_to_string(
        "vehicle/masters/_vehicle_master_table.html", context, request=request
    )
    return JsonResponse({
        "table_html": table_html,
        "total_count": context["total_count"],
        "search": context["search"],
    })
