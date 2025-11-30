from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.db.models import Q
from django.contrib import messages
from django.core.exceptions import ValidationError

# from ..models import transport_model as TransportMaster, driver_model as DriverMaster, assignment_models as HorseTrolleyAssignment
from ..models import TransportMaster, DriverMaster, HorseTrolleyAssignment
import re


def autocomplete_horse(request):
    query = request.GET.get("q", "")
    if len(query) >= 2:
        horses = TransportMaster.objects.filter(horse_number__icontains=query).values(
            "horse_number", "trolley_number"
        )[:10]
        return JsonResponse(list(horses), safe=False)
    return JsonResponse([], safe=False)


def autocomplete_trolley(request):
    query = request.GET.get("q", "")
    if len(query) >= 2:
        trolleys = (
            TransportMaster.objects.filter(trolley_number__icontains=query)
            .exclude(trolley_number__isnull=True)
            .values("trolley_number")[:10]
        )
        return JsonResponse(list(trolleys), safe=False)
    return JsonResponse([], safe=False)


def autocomplete_driver(request):
    query = request.GET.get("q", "")
    if len(query) >= 2:
        drivers = DriverMaster.objects.filter(
            Q(employee_code__icontains=query) | Q(employee_name__icontains=query),
            is_active=True,
        )[:10]

        results = [
            {
                "employee_code": driver.employee_code,
                "employee_name": driver.employee_name,
            }
            for driver in drivers
        ]

        return JsonResponse(results, safe=False)
    return JsonResponse([], safe=False)
