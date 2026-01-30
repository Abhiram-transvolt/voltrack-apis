# Timebox Reason API endpoint
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
import json
import logging

logger = logging.getLogger(__name__)


@login_required
@require_http_methods(["POST"])
@csrf_exempt
def save_timebox_reason(request):
    """
    API endpoint to save timebox reason to TimeboxReason model.
    Expected POST data:
    {
        "vehicle_number": "MH18BZ3029",
        "driver_name": "John Doe",
        "driver_phone": "9876543210",
        "reason": "Traffic delay at checkpoint"
    }
    """
    try:
        from roster.models import TimeboxReason
        
        data = json.loads(request.body)
        
        vehicle_number = data.get('vehicle_number', '').strip()
        driver_name = data.get('driver_name', '').strip()
        driver_phone = data.get('driver_phone', '').strip()
        reason = data.get('reason', '').strip()
        
        # Validate required fields
        if not vehicle_number:
            return JsonResponse({'success': False, 'error': 'Vehicle number is required'}, status=400)
        if not reason:
            return JsonResponse({'success': False, 'error': 'Reason is required'}, status=400)
        
        # Create timebox reason entry
        timebox_reason = TimeboxReason.objects.create(
            vehicle_number=vehicle_number,
            driver_name=driver_name or 'N/A',
            driver_phone=driver_phone or 'N/A',
            reason=reason,
            logged_by=request.user
        )
        
        logger.info(f"Timebox reason saved: {vehicle_number} - {reason[:50]}... by {request.user.username}")
        
        return JsonResponse({
            'success': True,
            'message': 'Reason saved successfully',
            'entry_id': timebox_reason.id,
            'logged_at': timebox_reason.logged_at.isoformat()
        })
        
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON data'}, status=400)
    except Exception as e:
        logger.error(f"Error saving timebox reason: {str(e)}")
        return JsonResponse({'success': False, 'error': str(e)}, status=500)
