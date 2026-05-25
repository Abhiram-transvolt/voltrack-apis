from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
import csv

from vehicle.forms import BatteryInterventionLogForm
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog, BatteryInterventionAttachment

__all__ = [
    'battery_intervention_logs',
    'battery_intervention_log_create',
    'battery_intervention_log_update',
    'battery_intervention_log_delete',
    'battery_intervention_log_attachments',
    'battery_intervention_logs_download_csv',
    'battery_intervention_log_details_api',
]


def _get_filtered_logs(request):
    spv = request.session.get("selected_project")
    qs = BatteryInterventionLog.objects.select_related('reported_by').all()

    if spv:
        qs = qs.filter(depot=spv)

    status_filter = request.GET.get('status', '')
    severity_filter = request.GET.get('severity', '')
    alarm_filter = request.GET.get('alarm_type', '')
    date_from = request.GET.get('date_from', '')
    date_to = request.GET.get('date_to', '')
    search = request.GET.get('search', '').strip()

    if status_filter:
        qs = qs.filter(status=status_filter)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if alarm_filter:
        qs = qs.filter(alarm_type=alarm_filter)
    if date_from:
        qs = qs.filter(issue_reported_date__gte=date_from)
    if date_to:
        qs = qs.filter(issue_reported_date__lte=date_to)
    if search:
        qs = qs.filter(
            Q(issue_id__icontains=search)
            | Q(vehicle_number__icontains=search)
            | Q(depot__icontains=search)
            | Q(project_depot__icontains=search)
            | Q(vehicle_model__icontains=search)
            | Q(issue__icontains=search)
            | Q(reported_by__username__icontains=search)
            | Q(reported_by__first_name__icontains=search)
            | Q(reported_by__last_name__icontains=search)
        )

    total = qs.count()
    critical_count = qs.filter(severity='critical').count()

    logs = qs.order_by('-issue_reported_date')
    paginator = Paginator(logs, 50)
    page_obj = paginator.get_page(request.GET.get('page') or 1)
    params = request.GET.copy()
    params.pop('page', None)
    query_string = params.urlencode()

    return {
        'logs': page_obj.object_list,
        'page_obj': page_obj,
        'query_string': query_string,
        'total': total,
        'critical_count': critical_count,
        'status_filter': status_filter,
        'severity_filter': severity_filter,
        'alarm_filter': alarm_filter,
        'date_from': date_from,
        'date_to': date_to,
        'search': search,
        'status_choices': BatteryInterventionLog._meta.get_field('status').choices,
        'severity_choices': BatteryInterventionLog._meta.get_field('severity').choices,
        'alarm_choices': BatteryInterventionLog.ALARM_TYPE_CHOICES,
        'spv': spv,
    }


def _current_user_display(user):
    return user.get_full_name() or user.get_username()


def _get_attachments_html(log):
    """Generate HTML for displaying attachments"""
    attachments = log.attachments.all()
    if not attachments:
        return '<p class="text-sm text-gray-500">No attachments</p>'
    
    html_parts = []
    for att in attachments:
        filename = att.file.name.split('/')[-1]
        html_parts.append(f'''
            <div class="flex items-center justify-between p-2 bg-blue-50 border border-blue-200 rounded text-sm">
                <div>
                    <p class="font-medium text-blue-900">{filename}</p>
                    <p class="text-xs text-gray-600">Uploaded: {att.uploaded_at.strftime('%Y-%m-%d %H:%M')}</p>
                </div>
                <a href="{att.file.url}" download class="text-blue-600 hover:text-blue-900">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 16v-4m0 0V8m0 4h4m-4 0H8"/>
                    </svg>
                </a>
            </div>
        ''')
    
    return ''.join(html_parts)


@login_required
def battery_intervention_logs(request):
    context = _get_filtered_logs(request)

    initial = {
        'issue_reported_date': timezone.localdate(),
        'reported_by': request.user,
    }
    context.update({
        'create_form': BatteryInterventionLogForm(prefix='create', initial=initial, project_name=context.get('spv')),
        'edit_form': BatteryInterventionLogForm(prefix='edit', project_name=context.get('spv')),
        'current_user_display': _current_user_display(request.user),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


@login_required
@require_POST
def battery_intervention_log_create(request):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    spv = request.session.get("selected_project")
    form = BatteryInterventionLogForm(request.POST, prefix='create', project_name=spv)

    if form.is_valid():
        log = form.save(commit=False)
        log.reported_by = request.user
        if spv:
            log.depot = spv
        log.save(user=request.user)

        # Handle file uploads
        files = request.FILES.getlist('attachmentFile')
        print(f"[DEBUG] Received {len(files)} files for log {log.issue_id}")
        for idx, file in enumerate(files):
            print(f"[DEBUG] File {idx+1}: {file.name} ({file.size} bytes)")
            BatteryInterventionAttachment.objects.create(
                intervention=log,
                file=file,
                uploaded_by=request.user
            )
        print(f"[DEBUG] Created {log.attachments.count()} attachments for log {log.issue_id}")

        if is_ajax:
            return JsonResponse({'success': True, 'message': 'Log created successfully.'})
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    if is_ajax:
        errors = {field: list(errs) for field, errs in form.errors.items()}
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    context = _get_filtered_logs(request)
    initial = {
        'issue_reported_date': timezone.localdate(),
        'reported_by': request.user,
    }
    context.update({
        'create_form': form,
        'edit_form': BatteryInterventionLogForm(prefix='edit', project_name=context.get('spv')),
        'show_create_modal': True,
        'current_user_display': _current_user_display(request.user),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


@login_required
@require_POST
def battery_intervention_log_update(request, log_id):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    spv = request.session.get("selected_project")
    form = BatteryInterventionLogForm(request.POST, instance=log, prefix='edit', project_name=spv)

    if form.is_valid():
        updated_log = form.save(commit=False)
        if not updated_log.reported_by:
            updated_log.reported_by = request.user
        if spv:
            updated_log.depot = spv
        updated_log.save(user=request.user)

        # Handle file uploads
        files = request.FILES.getlist('attachmentFile')
        print(f"[DEBUG] Received {len(files)} files for log {log.issue_id} (update)")
        for idx, file in enumerate(files):
            print(f"[DEBUG] File {idx+1}: {file.name} ({file.size} bytes)")
            BatteryInterventionAttachment.objects.create(
                intervention=updated_log,
                file=file,
                uploaded_by=request.user
            )
        print(f"[DEBUG] Log {log.issue_id} now has {updated_log.attachments.count()} total attachments")

        if is_ajax:
            return JsonResponse({'success': True, 'message': 'Log updated successfully.'})
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    if is_ajax:
        errors = {field: list(errs) for field, errs in form.errors.items()}
        return JsonResponse({'success': False, 'errors': errors}, status=400)

    context = _get_filtered_logs(request)
    initial = {'issue_reported_date': timezone.localdate()}
    context.update({
        'create_form': BatteryInterventionLogForm(prefix='create', initial=initial, project_name=context.get('spv')),
        'edit_form': form,
        'edit_log_id': log_id,
        'edit_issue_id': log.issue_id,
        'show_edit_modal': True,
        'current_user_display': _current_user_display(request.user),
    })
    return render(request, 'vehicle/battery_intervention_logs.html', context)


@login_required
@require_POST
def battery_intervention_log_delete(request, log_id):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if not (request.user.is_staff or request.user.is_superuser):
        if is_ajax:
            return JsonResponse(
                {'success': False, 'errors': {'__all__': ['You do not have permission to delete logs.']}},
                status=403,
            )
        return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')

    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    issue_id = log.issue_id
    log.delete()

    if is_ajax:
        return JsonResponse({'success': True, 'message': f'Log {issue_id} deleted.'})
    return redirect(request.POST.get('next') or 'vehicle:battery_intervention_logs')


@login_required
def battery_intervention_log_attachments(request, log_id):
    """Fetch attachments for a log as JSON"""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    attachments = log.attachments.all()
    
    attachment_list = [
        {
            'id': att.id,
            'filename': att.file.name.split('/')[-1],
            'url': att.file.url,
            'uploaded_at': att.uploaded_at.isoformat(),
            'uploaded_by': att.uploaded_by.get_full_name() if att.uploaded_by else 'Unknown',
        }
        for att in attachments
    ]
    
    return JsonResponse({
        'success': True,
        'attachments': attachment_list
    })


@login_required
def battery_intervention_log_details_api(request, log_id):
    """Fetch full log details as JSON for modal"""
    log = get_object_or_404(BatteryInterventionLog, pk=log_id)
    
    return JsonResponse({
        'success': True,
        'log': {
            'id': log.id,
            'issue_id': log.issue_id,
            'issue_reported_date': log.issue_reported_date.strftime('%b %d, %Y'),
            'issue_resolved_date': log.issue_resolved_date.strftime('%b %d, %Y') if log.issue_resolved_date else '—',
            'vehicle_number': log.vehicle_number,
            'vehicle_model': log.vehicle_model or '—',
            'depot': log.depot,
            'project_depot': log.project_depot or '—',
            'alarm_type': log.get_alarm_type_display(),
            'severity': log.get_severity_display(),
            'severity_value': log.severity,
            'status': log.get_status_display(),
            'status_value': log.status,
            'issue': log.issue or 'No description available',
            'cause': log.cause or 'Not specified',
            'solution': log.solution or 'Not specified',
            'observation': log.observation or 'Not specified',
            'preventive_measures': log.preventive_measures or 'Not specified',
            'downtime_hours': log.downtime_hours or 'Not recorded',
            'remarks': log.remarks or 'No remarks',
            'reported_by': log.reported_by.get_full_name() if log.reported_by else '—',
            'resolved_by': log.resolved_by or 'Not specified',
            'rca_category': log.get_rca_category_display() if log.rca_category else '—',
            'effectiveness_check': log.get_effectiveness_check_display(),
        }
    })


@login_required
def battery_intervention_logs_download_csv(request):
    """Download filtered battery intervention logs as CSV"""
    spv = request.session.get("selected_project")
    qs = BatteryInterventionLog.objects.select_related('reported_by').all()

    if spv:
        qs = qs.filter(depot=spv)

    status_filter = request.GET.get('status', '')
    severity_filter = request.GET.get('severity', '')
    alarm_filter = request.GET.get('alarm_type', '')
    date_from = request.GET.get('date_from', '')
    date_to = request.GET.get('date_to', '')
    search = request.GET.get('search', '').strip()

    if status_filter:
        qs = qs.filter(status=status_filter)
    if severity_filter:
        qs = qs.filter(severity=severity_filter)
    if alarm_filter:
        qs = qs.filter(alarm_type=alarm_filter)
    if date_from:
        qs = qs.filter(issue_reported_date__gte=date_from)
    if date_to:
        qs = qs.filter(issue_reported_date__lte=date_to)
    if search:
        qs = qs.filter(
            Q(issue_id__icontains=search)
            | Q(vehicle_number__icontains=search)
            | Q(depot__icontains=search)
            | Q(project_depot__icontains=search)
            | Q(vehicle_model__icontains=search)
            | Q(issue__icontains=search)
            | Q(reported_by__username__icontains=search)
            | Q(reported_by__first_name__icontains=search)
            | Q(reported_by__last_name__icontains=search)
        )

    logs = qs.order_by('-issue_reported_date')

    # Create CSV response
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="battery_intervention_logs.csv"'

    writer = csv.writer(response)
    writer.writerow([
        'No.',
        'Reported Date',
        'Vehicle',
        'Depot',
        'Project Depot',
        'Alarm Type',
        'Issue',
        'Severity',
        'Status',
        'Reported By',
        'Remarks'
    ])

    for idx, log in enumerate(logs, 1):
        writer.writerow([
            idx,
            log.issue_reported_date,
            log.vehicle_number,
            log.depot,
            log.project_depot or '',
            log.get_alarm_type_display(),
            log.issue or '',
            log.get_severity_display(),
            log.get_status_display(),
            log.reported_by.get_full_name() if log.reported_by else '',
            log.remarks or ''
        ])

    return response
