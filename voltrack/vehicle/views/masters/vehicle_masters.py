from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db.models import Q

from dashboard.models.vehicleTypeMaster.vehicleMaster import Vehicle


@login_required
def vehicle_master(request):
    search = request.GET.get("q", "").strip()
    page = request.GET.get("page", 1)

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

    total_count = vehicles.count()

    # Pagination
    paginator = Paginator(vehicles, 20)  # 20 vehicles per page
    try:
        page_obj = paginator.page(page)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    context = {
        "vehicles": page_obj.object_list,
        "page_obj": page_obj,
        "search": search,
        "total_count": total_count,
    }
    return render(request, "vehicle/masters/vehicle_masters.html", context)
