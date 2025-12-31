"""
MIS (Management Information System) Views
==========================================
Core views for trip reports, daily logs, and analytics.
"""

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt

from .models import DailyLog, CalculatedTrip
from .services.trip_report_orchestrator import TripReportOrchestrator

from datetime import datetime, date, timedelta
import logging

logger = logging.getLogger(__name__)


# ===== DASHBOARD =====

@login_required
def mis_dashboard(request):
    """MIS Dashboard with key statistics and recent logs."""
    from django.db.models import Count
    
    current_month = datetime.now().month
    current_year = datetime.now().year
    
    total_logs = DailyLog.objects.count()
    logs_this_month = DailyLog.objects.filter(
        log_date__month=current_month,
        log_date__year=current_year
    ).count()
    recent_logs = DailyLog.objects.order_by('-log_date', '-created_at')[:10]
    
    context = {
        'total_logs': total_logs,
        'logs_this_month': logs_this_month,
        'recent_logs': recent_logs,
    }
    return render(request, 'mis/dashboard.html', context)


# ===== DAILY LOG MANAGEMENT =====

@login_required
def manual_entry(request):
    """Create a new daily log entry."""
    if request.method == 'POST':
        try:
            log = DailyLog(
                log_date=request.POST.get('log_date'),
                driver_id=request.POST.get('driver_id') or None,
                lr=request.POST.get('lr') or None,
                from_location=request.POST.get('from_location') or None,
                trailer_no=request.POST.get('trailer_no') or None,
                horse_no=request.POST.get('horse_no') or None,
                trailer_oem=request.POST.get('trailer_oem') or None,
                delivery_no=request.POST.get('delivery_no') or None,
                tonnage_load=request.POST.get('tonnage_load') or None,
                toll_paid_manawar_jhulwania=request.POST.get('toll_paid_manawar_jhulwania') or None,
                driver_id_jhulwania=request.POST.get('driver_id_jhulwania') or None,
                trailer_no_jhulwania=request.POST.get('trailer_no_jhulwania') or None,
                horse_no_jhulwania=request.POST.get('horse_no_jhulwania') or None,
                toll_paid_jhulwania_dhule=request.POST.get('toll_paid_jhulwania_dhule') or None,
                tonnage_unload=request.POST.get('tonnage_unload') or None,
                maintenance=request.POST.get('maintenance') or None,
                created_by=request.user
            )
            log.full_clean()
            log.save()
            messages.success(request, 'Daily log entry created successfully')
            return redirect('mis:dashboard')
        except Exception as e:
            messages.error(request, f'Error creating log entry: {str(e)}')
    
    return render(request, 'mis/manual_entry.html')


@login_required
def log_detail(request, log_id):
    """View daily log details."""
    log = get_object_or_404(DailyLog, id=log_id)
    return render(request, 'mis/log_detail.html', {'log': log})


@login_required
def log_edit(request, log_id):
    """Edit an existing daily log entry."""
    log = get_object_or_404(DailyLog, id=log_id)
    
    if request.method == 'POST':
        try:
            for field in [
                'log_date', 'driver_id', 'lr', 'from_location', 'trailer_no', 'horse_no',
                'trailer_oem', 'delivery_no', 'tonnage_load', 'toll_paid_manawar_jhulwania',
                'driver_id_jhulwania', 'trailer_no_jhulwania', 'horse_no_jhulwania',
                'toll_paid_jhulwania_dhule', 'tonnage_unload', 'maintenance'
            ]:
                value = request.POST.get(field)
                if value or value == '':
                    setattr(log, field, value or None)
            
            log.full_clean()
            log.save()
            messages.success(request, 'Log entry updated successfully')
            return redirect('mis:log_detail', log_id=log_id)
        except Exception as e:
            messages.error(request, f'Error updating log entry: {str(e)}')
    
    return render(request, 'mis/log_edit.html', {'log': log})


@login_required
def log_delete(request, log_id):
    """Delete a daily log entry."""
    log = get_object_or_404(DailyLog, id=log_id)
    log.delete()
    messages.success(request, 'Log entry deleted successfully')
    return redirect('mis:dashboard')


# ===== REPORT GENERATION =====

@login_required
def generate_report_view(request):
    """Report generation page with date range and type selection."""
    context = {
        'today': date.today(),
        'week_ago': date.today() - timedelta(days=7),
    }
    return render(request, 'mis/generate_report.html', context)


@login_required
def download_report(request):
    """Generate and download trip report based on selected date range."""
    try:
        start_date_str = request.GET.get('start_date')
        end_date_str = request.GET.get('end_date')
        report_type = request.GET.get('report_type', 'daily')
        vehicle_no = request.GET.get('vehicle_no', None)
        
        if not start_date_str or not end_date_str:
            messages.error(request, 'Start date and end date are required')
            return redirect('mis:generate_report')
        
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        if start_date > end_date:
            messages.error(request, 'Start date must be before or equal to end date')
            return redirect('mis:generate_report')
        
        # Check if cached data exists for this date range
        cached_count = CalculatedTrip.objects.filter(
            log_date__gte=start_date,
            log_date__lte=end_date
        ).count()
        
        # Use cached data if available, or calculate if needed
        date_range_days = (end_date - start_date).days + 1
        use_cached = cached_count > 0
        
        
        logger.info(
            f"User {request.user.username} generating {report_type} report: "
            f"{start_date} to {end_date} (cached: {cached_count} trips)"
        )
        
        orchestrator = TripReportOrchestrator()
        excel_file = orchestrator.generate_report(
            start_date=start_date,
            end_date=end_date,
            report_type=report_type,
            vehicle_no=vehicle_no,
            save_to_db=True,
            use_cached=use_cached
        )
        
        filename = f"trip_report_{report_type}_{start_date}_{end_date}.xlsx"
        response = HttpResponse(
            excel_file.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        logger.info(f"Report generated successfully: {filename}")
        return response
        
    except Exception as e:
        logger.error(f"Error generating report: {e}", exc_info=True)
        messages.error(request, f'Error generating report: {str(e)}')
        return redirect('mis:generate_report')


# ===== CACHE & CALCULATION =====

@login_required
def calculate_daily_cache(request):
    """Manually trigger daily calculation to cache trips for yesterday and today."""
    try:
        from django.core.management import call_command
        
        days = request.GET.get('days', 2)
        force = request.GET.get('force', 'false').lower() == 'true'
        
        logger.info(f"User {request.user.username} triggered daily cache calculation")
        
        call_command(
            'calculate_daily_trips',
            days=int(days),
            force=force,
            verbosity=2
        )
        
        today = date.today()
        cached_count = CalculatedTrip.objects.filter(
            log_date__gte=today - timedelta(days=int(days)-1),
            log_date__lte=today
        ).count()
        
        return JsonResponse({
            'success': True,
            'message': f'Daily cache calculation completed. {cached_count} trips cached.',
            'cached_trips': cached_count
        })
        
    except Exception as e:
        logger.error(f"Error in daily cache calculation: {e}", exc_info=True)
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def calculate_trips_background(request):
    """Calculate trips for a date range and save to database."""
    try:
        start_date_str = request.POST.get('start_date')
        end_date_str = request.POST.get('end_date')
        vehicle_no = request.POST.get('vehicle_no', None)
        
        if not start_date_str or not end_date_str:
            return JsonResponse({'error': 'Start date and end date are required'}, status=400)
        
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        
        orchestrator = TripReportOrchestrator()
        saved_count = orchestrator.calculate_and_save_trips(
            start_date=start_date,
            end_date=end_date,
            vehicle_no=vehicle_no
        )
        
        return JsonResponse({
            'success': True,
            'message': f'Successfully calculated and saved {saved_count} trips',
            'count': saved_count
        })
        
    except Exception as e:
        logger.error(f"Error calculating trips: {e}", exc_info=True)
        return JsonResponse({'error': str(e)}, status=500)


# ===== API ENDPOINTS =====

@require_http_methods(["GET"])
def quick_report_status(request):
    """Check if trips are cached in database for the last 7 days."""
    end_date = date.today()
    start_date = end_date - timedelta(days=7)
    
    count = CalculatedTrip.objects.filter(
        log_date__gte=start_date,
        log_date__lte=end_date
    ).count()
    
    return JsonResponse({
        'status': 'ready' if count > 0 else 'no_data',
        'trip_count': count,
        'date_range': {
            'start': str(start_date),
            'end': str(end_date),
        }
    })


@require_http_methods(["GET"])
def download_cached_report(request):
    """Fast report download from cached database (2-3 seconds)."""
    try:
        end_date = date.today()
        start_date = end_date - timedelta(days=7)
        
        trips = CalculatedTrip.objects.filter(
            log_date__gte=start_date,
            log_date__lte=end_date
        ).values()
        
        if not trips:
            return JsonResponse({'error': 'No cached trips available'}, status=404)
        
        orchestrator = TripReportOrchestrator()
        excel_file = orchestrator.report_generator.generate_daily_report(
            list(trips),
            start_date
        )
        
        response = HttpResponse(
            excel_file.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="cached_report_{start_date}_{end_date}.xlsx"'
        
        return response
        
    except Exception as e:
        logger.error(f"Error downloading cached report: {e}", exc_info=True)
        return JsonResponse({'error': str(e)}, status=500)


# ===== EXCEL UPLOAD =====

@login_required
@require_http_methods(["POST"])
def upload_excel(request):
    """Handle Excel file upload for bulk daily log entries."""
    try:
        import openpyxl
        from decimal import Decimal
        
        if 'excel_file' not in request.FILES:
            messages.error(request, 'No Excel file provided')
            return redirect('mis:dashboard')
        
        excel_file = request.FILES['excel_file']
        
        # Load workbook
        workbook = openpyxl.load_workbook(excel_file)
        worksheet = workbook.active
        
        created_count = 0
        error_rows = []
        
        # Skip header row (row 1)
        for row_idx, row in enumerate(worksheet.iter_rows(min_row=2, values_only=False), start=2):
            try:
                # Extract cell values
                vehicle_no = row[0].value if row[0] else None
                log_date_cell = row[1].value if len(row) > 1 else None
                charging_start_cell = row[2].value if len(row) > 2 else None
                charging_end_cell = row[3].value if len(row) > 3 else None
                start_soc_cell = row[4].value if len(row) > 4 else None
                end_soc_cell = row[5].value if len(row) > 5 else None
                km_driven_cell = row[6].value if len(row) > 6 else None
                remarks_cell = row[7].value if len(row) > 7 else None
                
                # Validate required fields
                if not vehicle_no:
                    error_rows.append((row_idx, 'Vehicle number is required'))
                    continue
                
                # Parse date
                if isinstance(log_date_cell, str):
                    log_date = datetime.strptime(log_date_cell, '%Y-%m-%d').date()
                else:
                    log_date = log_date_cell
                
                if not log_date:
                    error_rows.append((row_idx, 'Log date is required'))
                    continue
                
                # Create or update log entry
                DailyLog.objects.update_or_create(
                    vehicle_no=str(vehicle_no),
                    log_date=log_date,
                    defaults={
                        'charging_start_time': charging_start_cell or '00:00',
                        'charging_end_time': charging_end_cell or '00:00',
                        'start_soc': Decimal(start_soc_cell) if start_soc_cell else Decimal('0'),
                        'end_soc': Decimal(end_soc_cell) if end_soc_cell else Decimal('0'),
                        'km_driven': Decimal(km_driven_cell) if km_driven_cell else Decimal('0'),
                        'remarks': remarks_cell or '',
                        'created_by': request.user,
                    }
                )
                created_count += 1
                
            except Exception as row_error:
                error_rows.append((row_idx, str(row_error)))
        
        # Provide feedback
        if created_count > 0:
            messages.success(request, f'Successfully imported {created_count} log entries')
        
        if error_rows:
            error_msg = f'Errors on rows: {", ".join(f"{r[0]} ({r[1]})" for r in error_rows[:5])}'
            if len(error_rows) > 5:
                error_msg += f' and {len(error_rows) - 5} more'
            messages.warning(request, error_msg)
        
        logger.info(f"Excel upload: {created_count} created, {len(error_rows)} errors by {request.user}")
        return redirect('mis:dashboard')
        
    except Exception as e:
        logger.error(f"Error uploading Excel file: {e}", exc_info=True)
        messages.error(request, f'Error processing Excel file: {str(e)}')
        return redirect('mis:dashboard')


@csrf_exempt
@login_required
def clear_trip_cache(request):
    """Clear all calculated trips from the cache/database."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        deleted, _ = CalculatedTrip.objects.all().delete()
        logger.info(f"User {request.user.username} cleared all calculated trips cache ({deleted} records deleted)")
        return JsonResponse({
            'success': True,
            'message': f'Cleared {deleted} cached trips.'
        })
    except Exception as e:
        logger.error(f"Error clearing trip cache: {e}", exc_info=True)
        return JsonResponse({'error': str(e)}, status=500)
