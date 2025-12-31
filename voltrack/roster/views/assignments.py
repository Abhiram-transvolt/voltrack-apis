from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.db.models import Q
from django.contrib import messages
from django.core.exceptions import ValidationError, PermissionDenied
from django.contrib.auth.decorators import login_required, user_passes_test
from ..models import TransportMaster, DriverMaster, HorseTrolleyAssignment, AssignmentLog
from django.views.decorators.cache import cache_page
import re


@login_required
def get_client_ip(request):
    """Get client IP address from request"""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip


def log_assignment_action(action, horse_number, driver, user, ip_address, previous_driver=None, notes=None, route=None, place=None, lr_number=None):
    """Helper function to log assignment actions"""
    log_entry = AssignmentLog(
        horse_number=horse_number,
        driver_code=driver.employee_code,
        driver_name=driver.employee_name,
        route=route,
        place=place,
        lr_number=lr_number,
        action=action,
        performed_by=user if user.is_authenticated else None,
        ip_address=ip_address,
        notes=notes
    )
    
    if previous_driver:
        log_entry.previous_driver_code = previous_driver.employee_code
        log_entry.previous_driver_name = previous_driver.employee_name
    
    log_entry.save()
    return log_entry


@login_required
def assignment_page(request):
    if request.method == "POST":
        try:
            horse_number = request.POST.get("horse_number", "").strip()
            driver_code = request.POST.get("driver_code", "").strip()
            route = request.POST.get("route", "").strip() or None
            place = request.POST.get("place", "").strip() or None
            lr_number = request.POST.get("lr_number", "").strip() or None
            
            # Only allow lr_number if place is DHAR
            if place != 'DHAR':
                lr_number = None

            if not horse_number or not driver_code:
                messages.error(request, "Please fill all required fields.")
                return redirect("roster:assignment_page")

            # Get the horse and driver objects
            try:
                horse = TransportMaster.objects.get(horse_number=horse_number)
            except TransportMaster.DoesNotExist:
                messages.error(request, f"Horse number '{horse_number}' not found in Transport Master.")
                return redirect("roster:assignment_page")

            try:
                driver = DriverMaster.objects.get(employee_code=driver_code)
            except DriverMaster.DoesNotExist:
                messages.error(request, f"Driver code '{driver_code}' not found in Driver Master.")
                return redirect("roster:assignment_page")

            # Check if driver is already assigned to a different vehicle
            existing_assignment = HorseTrolleyAssignment.objects.filter(
                driver=driver
            ).exclude(horse=horse).first()
            
            if existing_assignment:
                messages.error(
                    request, 
                    f"Driver {driver.employee_name} is already assigned to vehicle {existing_assignment.horse_number}. "
                    f"Please unassign them first before assigning to {horse_number}."
                )
                return redirect("roster:assignment_page")

            # Check if assignment already exists to preserve LR number
            existing_assignment = HorseTrolleyAssignment.objects.filter(horse=horse).first()
            previous_driver = None
            
            # Prepare defaults for update_or_create
            update_defaults = {
                'driver': driver,
                'route': route,
                'place': place,
            }
            
            # LR number logic:
            # - If creating new assignment: use the provided lr_number (only if place is DHAR)
            # - If updating existing assignment: preserve existing lr_number (don't change it)
            if existing_assignment:
                # Updating - preserve existing LR number
                update_defaults['lr_number'] = existing_assignment.lr_number
                previous_driver = existing_assignment.driver if existing_assignment.driver != driver else None
            else:
                # Creating new - set LR number only if place is DHAR
                update_defaults['lr_number'] = lr_number if place == 'DHAR' else None
            
            # Create or update assignment using ForeignKey relationships
            assignment, created = HorseTrolleyAssignment.objects.update_or_create(
                horse=horse,
                defaults=update_defaults
            )
            
            # Log the action
            ip_address = get_client_ip(request)
            action = 'CREATE' if created else 'UPDATE'
            
            log_assignment_action(
                action=action,
                horse_number=horse_number,
                driver=driver,
                user=request.user,
                ip_address=ip_address,
                previous_driver=previous_driver,
                route=route,
                place=place,
                lr_number=assignment.lr_number,  # Use the actual LR number from assignment
                notes=f"Assignment {'created' if created else 'updated'} via web form"
            )
            
            action_text = "created" if created else "updated"
            messages.success(request, f"Assignment {action_text} successfully!")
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

    # Use select_related to optimize queries
    assignments = HorseTrolleyAssignment.objects.select_related('horse', 'driver').all()

    # Apply search filter if query exists
    if search_query:
        assignments = assignments.filter(
            Q(horse__horse_number__icontains=search_query)
            | Q(driver__employee_code__icontains=search_query)
            | Q(driver__employee_name__icontains=search_query)
        )[:50]
    else:
        assignments = assignments[:50]

    return render(
        request,
        "assignment.html",
        {"assignments": assignments, "search_query": search_query},
    )


@login_required
@user_passes_test(lambda u: u.is_staff or u.is_superuser, login_url='/admin/login/')
def assignment_logs_page(request):
    """
    Display assignment logs with filtering and search.
    Shows who created/updated/deleted assignments and when.
    Only accessible to admin/staff users.
    """
    # Get filters
    action_filter = request.GET.get('action', '')
    search_query = request.GET.get('search', '').strip()
    
    # Base query
    logs = AssignmentLog.objects.select_related('performed_by').all()
    
    # Apply action filter
    if action_filter:
        logs = logs.filter(action=action_filter)
    
    # Apply search filter
    if search_query:
        logs = logs.filter(
            Q(horse_number__icontains=search_query) |
            Q(driver_name__icontains=search_query) |
            Q(driver_code__icontains=search_query) |
            Q(performed_by__username__icontains=search_query)
        )
    
    # Limit results
    logs = logs[:100]
    
    return render(
        request,
        "assignment_logs.html",
        {
            "logs": logs,
            "search_query": search_query,
            "action_filter": action_filter,
        },
    )
