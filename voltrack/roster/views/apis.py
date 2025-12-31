from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.db.models import Q
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.db import transaction
import json
import logging

# from ..models import transport_model as TransportMaster, driver_model as DriverMaster, assignment_models as HorseTrolleyAssignment
from ..models import TransportMaster, DriverMaster, HorseTrolleyAssignment, AssignmentLog
from django.contrib.auth.decorators import login_required
import re

logger = logging.getLogger(__name__)


def get_client_ip(request):
    """Get client IP address from request"""
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip


def log_assignment_action(action, horse_number, driver, user, ip_address, previous_driver=None, notes=None):
    """Helper function to log assignment actions"""
    log_entry = AssignmentLog(
        horse_number=horse_number,
        driver_code=driver.employee_code,
        driver_name=driver.employee_name,
        action=action,
        performed_by=user if user and user.is_authenticated else None,
        ip_address=ip_address,
        notes=notes
    )
    
    if previous_driver:
        log_entry.previous_driver_code = previous_driver.employee_code
        log_entry.previous_driver_name = previous_driver.employee_name
    
    log_entry.save()
    return log_entry


@login_required
def autocomplete_horse(request):
    query = request.GET.get("q", "")
    if len(query) >= 2:
        horses = TransportMaster.objects.filter(horse_number__icontains=query).values(
            "horse_number"
        )[:10]
        return JsonResponse(list(horses), safe=False)
    return JsonResponse([], safe=False)


@login_required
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


@login_required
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


@login_required
@require_http_methods(["GET"])
def get_drivers_api(request):
    """
    API endpoint to get list of all drivers.
    Returns driver details for dropdown population.
    
    Usage: GET /roster/api/drivers/
    """
    try:
        drivers = DriverMaster.objects.all().order_by('employee_name')
        
        driver_list = []
        for driver in drivers:
            driver_list.append({
                'employee_code': driver.employee_code,
                'employee_name': driver.employee_name,
                'phone': driver.phone if driver.phone else None,
                'is_active': driver.is_active
            })
        
        return JsonResponse({
            'success': True,
            'drivers': driver_list,
            'count': len(driver_list)
        })
    except Exception as e:
        logger.error(f"Error fetching drivers: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def assign_driver_api(request):
    """
    API endpoint to assign or update driver for a vehicle.
    Creates or updates HorseTrolleyAssignment record.
    
    Usage: POST /roster/api/assign-driver/
    Body: {"horse_number": "MH12AB1234", "driver_code": "DRV001"}
    """
    try:
        data = json.loads(request.body)
        horse_number = data.get('horse_number')
        driver_code = data.get('driver_code')
        
        if not horse_number or not driver_code:
            return JsonResponse({
                'success': False,
                'message': 'Missing horse_number or driver_code'
            }, status=400)
        
        # Validate that horse exists
        try:
            horse = TransportMaster.objects.get(horse_number=horse_number)
        except TransportMaster.DoesNotExist:
            return JsonResponse({
                'success': False,
                'message': f'Vehicle {horse_number} not found in transport master'
            }, status=404)
        
        # Validate that driver exists and is active
        try:
            driver = DriverMaster.objects.get(employee_code=driver_code)
            if not driver.is_active:
                return JsonResponse({
                    'success': False,
                    'message': f'Driver {driver.employee_name} is not active'
                }, status=400)
        except DriverMaster.DoesNotExist:
            return JsonResponse({
                'success': False,
                'message': f'Driver {driver_code} not found'
            }, status=404)
        
        # Check if driver is already assigned to a different vehicle
        existing_assignment = HorseTrolleyAssignment.objects.filter(
            driver=driver
        ).exclude(horse=horse).first()
        
        if existing_assignment:
            return JsonResponse({
                'success': False,
                'message': f'Driver {driver.employee_name} is already assigned to vehicle {existing_assignment.horse_number}. Please unassign them first.'
            }, status=400)
        
        # Create or update assignment using update_or_create (unique constraint on horse)
        with transaction.atomic():
            # Get existing assignment to check for updates
            existing = HorseTrolleyAssignment.objects.filter(horse=horse).first()
            previous_driver = existing.driver if existing else None
            
            assignment, created = HorseTrolleyAssignment.objects.update_or_create(
                horse=horse,
                defaults={
                    'driver': driver
                }
            )
            
            # Clear driver cache for this vehicle
            from roster.services.driverService import clear_driver_cache
            clear_driver_cache(horse_number)
            
            # Log the action
            ip_address = get_client_ip(request)
            action = 'CREATE' if created else 'UPDATE'
            
            log_assignment_action(
                action=action,
                horse_number=horse_number,
                driver=driver,
                user=request.user,
                ip_address=ip_address,
                previous_driver=previous_driver if not created and previous_driver != driver else None,
                notes=f"Assignment {'created' if created else 'updated'} via API"
            )
        
        action = 'assigned' if created else 'updated'
        
        return JsonResponse({
            'success': True,
            'message': f'Driver {driver.employee_name} successfully {action} to vehicle {horse_number}',
            'assignment': {
                'horse_number': horse_number,
                'driver_code': driver.employee_code,
                'driver_name': driver.employee_name,
                'driver_phone': driver.phone if driver.phone else 'N/A',
                'assigned_date': assignment.assigned_date.strftime('%Y-%m-%d %H:%M:%S') if assignment.assigned_date else None
            }
        })
        
    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'message': 'Invalid JSON data'
        }, status=400)
    except Exception as e:
        logger.error(f"Error assigning driver: {str(e)}")
        return JsonResponse({
            'success': False,
            'message': str(e)
        }, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def unassign_driver_api(request):
    """
    API endpoint to unassign driver from a vehicle.
    Removes HorseTrolleyAssignment record.
    
    Usage: POST /roster/api/unassign-driver/
    Body: {"horse_number": "MH12AB1234"}
    """
    try:
        data = json.loads(request.body)
        horse_number = data.get('horse_number')
        
        if not horse_number:
            return JsonResponse({
                'success': False,
                'message': 'Missing horse_number'
            }, status=400)
        
        # Find and delete the assignment
        try:
            assignment = HorseTrolleyAssignment.objects.get(horse__horse_number=horse_number)
            driver_name = assignment.driver.employee_name if assignment.driver else 'Unknown'
            driver = assignment.driver
            
            with transaction.atomic():
                # Log deletion before deleting
                ip_address = get_client_ip(request)
                log_assignment_action(
                    action='DELETE',
                    horse_number=horse_number,
                    driver=driver,
                    user=request.user,
                    ip_address=ip_address,
                    notes=f"Assignment deleted via API"
                )
                
                assignment.delete()
                
                # Clear driver cache for this vehicle
                from roster.services.driverService import clear_driver_cache
                clear_driver_cache(horse_number)
            
            return JsonResponse({
                'success': True,
                'message': f'Driver {driver_name} successfully unassigned from vehicle {horse_number}'
            })
            
        except HorseTrolleyAssignment.DoesNotExist:
            return JsonResponse({
                'success': False,
                'message': f'No driver assignment found for vehicle {horse_number}'
            }, status=404)
        
    except json.JSONDecodeError:
        return JsonResponse({
            'success': False,
            'message': 'Invalid JSON data'
        }, status=400)
    except Exception as e:
        logger.error(f"Error unassigning driver: {str(e)}")
        return JsonResponse({
            'success': False,
            'message': str(e)
        }, status=500)
