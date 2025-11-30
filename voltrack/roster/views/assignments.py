from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.db.models import Q
from django.contrib import messages
from django.core.exceptions import ValidationError
from ..models import DriverMaster, HorseTrolleyAssignment
from django.views.decorators.cache import cache_page
import re


def assignment_page(request):
    if request.method == "POST":
        try:
            horse_number = request.POST.get("horse_number", "").strip()
            trolley_number = request.POST.get("trolley_number", "").strip()
            driver_code = request.POST.get("driver_code", "").strip()
            driver_name = request.POST.get("driver_name", "").strip()

            if not horse_number or not driver_code or not driver_name:
                messages.error(request, "Please fill all required fields.")
                return redirect("roster:assignment_page")

            assignment = HorseTrolleyAssignment(
                horse_number=horse_number,
                trolley_number=trolley_number if trolley_number else None,
                driver_code=driver_code,
                driver_name=driver_name,
            )
            assignment.full_clean()
            assignment.save()

            messages.success(request, "Assignment created successfully!")
            return redirect("roster:assignment_page")
        except ValidationError as e:
            error_message = " ".join(
                [
                    f"{field}: {', '.join(errors)}"
                    for field, errors in e.message_dict.items()
                ]
            )
            messages.error(request, f"Validation Error: {error_message}")
            return redirect("roster:assignment_page")
        except Exception as e:
            messages.error(request, f"Error: {str(e)}")
            return redirect("roster:assignment_page")

    # Get search query
    search_query = request.GET.get("search", "").strip()

    assignments = HorseTrolleyAssignment.objects.all()

    # Apply search filter if query exists
    if search_query:
        assignments = assignments.filter(
            Q(horse_number__icontains=search_query)
            | Q(trolley_number__icontains=search_query)
            | Q(driver_code__icontains=search_query)
            | Q(driver_name__icontains=search_query)
        )[:50]
    else:
        assignments = assignments[:50]

    # Attach driver phone numbers
    for assignment in assignments:
        try:
            driver = DriverMaster.objects.get(employee_code=assignment.driver_code)
            assignment.driver_phone = driver.phone
        except DriverMaster.DoesNotExist:
            assignment.driver_phone = None

    return render(
        request,
        "assignment.html",
        {"assignments": assignments, "search_query": search_query},
    )
