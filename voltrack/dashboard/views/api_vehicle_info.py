from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from vehicle.service.vehicle_info_service import get_vehicle_info


@login_required
@require_http_methods(["GET"])
def vehicle_info(request):
    vehicle_number = request.GET.get("vehicle_number", "").strip()

    if not vehicle_number:
        return JsonResponse(
            {"success": False, "error": "vehicle_number is required"}, status=400
        )

    result = get_vehicle_info(vehicle_number)
    status = 200 if result.get("success") else 404

    return JsonResponse(result, status=status)
