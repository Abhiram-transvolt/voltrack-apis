"""DTC Alerts day-wise downloads (detailed or summarised): start a background job, check on it, fetch the finished file."""
from datetime import date

from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import Http404, JsonResponse, StreamingHttpResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from reports.models.report_export_job import ReportExportJob
from reports.report_exports import REPORT_TYPES
from dashboard.models import UserProfile
from reports.tasks import enqueue_report_export
from vehicle.views.vehicle_alerts import NO_DATA_PROJECTS

REPORT_TYPE_BY_KIND = {
    'detailed': ReportExportJob.ReportType.DTC_DAYWISE,
    'summarised': ReportExportJob.ReportType.DTC_DAYWISE_SUMMARY,
}
MAX_PERIOD_DAYS = 366
MAX_ACTIVE_JOBS = 2      # downloads one user can have building at once; each one pulls the whole period
SEVERITIES = {'Critical', 'High', 'Medium', 'Low', 'Unknown'}


def _job_view(job):
    return {
        'job_id': job.id,
        'report_type': job.report_type,
        'status': job.status,
        'status_display': job.get_status_display(),
        'is_active': job.is_active,
        'ready': job.ready,
        'error': job.error,
        'row_count': job.row_count,
        'file_name': job.file_name,
        'download_url': f"{reverse('vehicle:vehicle_alerts_export_download')}?job={job.id}" if job.ready else '',
        'created_at': timezone.localtime(job.created_at).isoformat(),
    }


def _own_job(request):
    try:
        return ReportExportJob.objects.get(pk=request.GET.get('job'), user=request.user, report_type__in=REPORT_TYPE_BY_KIND.values())
    except (ReportExportJob.DoesNotExist, ValueError, TypeError):
        raise Http404('job not found')


@login_required
@require_POST
def vehicle_alerts_export_start(request):
    """Queue the day-wise report for the page's current period and filters; returns at once."""
    report_type = REPORT_TYPE_BY_KIND.get(request.POST.get('report', 'detailed').strip().lower())
    if not report_type:
        return JsonResponse({'success': False, 'error': 'Choose the detailed or the summarised report.'}, status=400)
    spv = request.session.get('selected_project')
    if not spv:
        return JsonResponse({'success': False, 'error': 'Select a project first.'}, status=400)
    if spv in NO_DATA_PROJECTS:
        return JsonResponse({'success': False, 'error': 'There are no DTC alerts for this project.'}, status=400)

    try:
        start = date.fromisoformat(request.POST.get('start_date', '').strip())
        end = date.fromisoformat(request.POST.get('end_date', '').strip())
    except ValueError:
        return JsonResponse({'success': False, 'error': 'Choose a start and end date first.'}, status=400)
    if start > end:
        return JsonResponse({'success': False, 'error': 'The start date must be on or before the end date.'}, status=400)
    if (end - start).days >= MAX_PERIOD_DAYS:
        return JsonResponse({'success': False, 'error': f'Choose a period of at most {MAX_PERIOD_DAYS} days.'}, status=400)

    severities = sorted({s.strip().title() for s in request.POST.get('severities', '').split(',')} & SEVERITIES)
    filters = {'spv': spv, 'start_date': start.isoformat(), 'end_date': end.isoformat()}
    for key in ('vehicle_number', 'dtc_code', 'system'):
        value = request.POST.get(key, '').strip()
        if value and value != 'all':
            filters[key] = value
    if severities:
        filters['severities'] = severities

    ReportExportJob.expire_stale(user=request.user)       # a job whose worker died must not block a new request

    # Serialised per user (the same lock the raw-data pages use), so two requests arriving together
    # cannot both pass the "already building" and "too many" checks.
    with transaction.atomic():
        UserProfile.objects.select_for_update().get_or_create(user=request.user)
        active_jobs = ReportExportJob.objects.filter(
            user=request.user, report_type__in=REPORT_TYPE_BY_KIND.values(),
            status__in=[ReportExportJob.Status.PENDING, ReportExportJob.Status.RUNNING],
        )
        # The same report already building: reuse it instead of starting a twin.
        active = active_jobs.filter(report_type=report_type, filters=filters).first()
        if active:
            return JsonResponse({'success': True, 'already_running': True, 'job': _job_view(active)})
        if active_jobs.count() >= MAX_ACTIVE_JOBS:
            return JsonResponse({
                'success': False, 'limit_reached': True,
                'error': 'You already have downloads being prepared. Wait for one to finish, then try again.',
            }, status=429)
        job = ReportExportJob.objects.create(user=request.user, report_type=report_type, filters=filters)

    task_id = enqueue_report_export(job.id)
    if task_id:
        ReportExportJob.objects.filter(pk=job.pk).update(celery_task_id=task_id)
    job.refresh_from_db()
    return JsonResponse({'success': True, 'already_running': False, 'job': _job_view(job)})


@login_required
@require_GET
def vehicle_alerts_export_status(request):
    return JsonResponse({'success': True, 'job': _job_view(_own_job(request))})


@login_required
@require_GET
def vehicle_alerts_export_download(request):
    job = _own_job(request)
    if not job.ready:
        raise Http404('file not ready yet')
    if not default_storage.exists(job.file_path):
        raise Http404('file is no longer available')
    spec = REPORT_TYPES[job.report_type]
    response = StreamingHttpResponse(default_storage.open(job.file_path, 'rb'), content_type=spec['content_type'])
    response['Content-Disposition'] = f'attachment; filename="{job.file_name or f"dtc_alerts_{job.id}.xlsx"}"'
    return response
