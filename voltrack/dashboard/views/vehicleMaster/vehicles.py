from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from dashboard.models import Vehicle


@login_required
def vehicle_list(request):
    """Display list of all vehicles with sortable columns.

    Supports sorting via GET param 'sort' (e.g. ?sort=registration_number or ?sort=-depot).
    Prefetches related model, vendor, and images for efficient queries.
    """
    # Get sort parameter from query string
    sort_by = request.GET.get("sort", "-updated_date")  # default: newest first

    # Valid sortable fields (protect against SQL injection)
    valid_sorts = [
        "registration_number",
        "-registration_number",
        "model__model_number",
        "-model__model_number",
        "model__vendor__vendor_name",
        "-model__vendor__vendor_name",
        "depot",
        "-depot",
        "battery_type",
        "-battery_type",
        "battery_capacity",
        "-battery_capacity",
        "odometer_reading",
        "-odometer_reading",
        "state_of_health",
        "-state_of_health",
        "updated_date",
        "-updated_date",
    ]

    if sort_by not in valid_sorts:
        sort_by = "-updated_date"

    # Query vehicles with related data
    vehicles = (
        Vehicle.objects.select_related("model", "model__vendor", "model__specification")
        .prefetch_related("model__images")
        .order_by(sort_by)
    )

    context = {
        "vehicles": vehicles,
        "current_sort": sort_by,
    }

    return render(request, "dashboard/vehicle_master/vehicle_list.html", context)


@login_required
def vehicle_detail(request, registration_number):
    """Display detailed information for a single vehicle.

    Shows vehicle info, photos, specifications, vendor details, and related data.
    """
    vehicle = get_object_or_404(
        Vehicle.objects.select_related(
            "model", "model__vendor", "model__specification"
        ).prefetch_related("model__images"),
        registration_number=registration_number,
    )

    # Get vehicle type images
    images = vehicle.model.images.all() if hasattr(vehicle.model, "images") else []

    # Get specification (OneToOne relationship)
    specification = None
    specs_dict = {}
    if hasattr(vehicle.model, "specification"):
        specification = vehicle.model.specification
        # Parse JSON specs if available
        if specification and hasattr(specification, "specs"):
            specs_dict = (
                specification.specs if isinstance(specification.specs, dict) else {}
            )

    context = {
        "vehicle": vehicle,
        "images": images,
        "specification": specification,
        "specs_dict": specs_dict,
    }

    return render(request, "dashboard/vehicle_master/vehicle_detail.html", context)
