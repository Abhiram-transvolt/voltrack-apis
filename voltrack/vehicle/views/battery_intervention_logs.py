from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
import requests

__all__ = ['battery_intervention_logs']


@login_required
def battery_intervention_logs(request):
    spv = request.session.get("selected_project")
    qs = BatteryInterventionLog.objects.select_related('reported_by').all()

    # ── Filter by selected project (SPV) ──────────────────────────────────────
    if spv:
        qs = qs.filter(depot=spv)

    # ── Filters ──────────────────────────────────────────────────────────────
    status_filter    = request.GET.get('status', '')
    severity_filter  = request.GET.get('severity', '')
    alarm_filter     = request.GET.get('alarm_type', '')
    date_from        = request.GET.get('date_from', '')
    date_to          = request.GET.get('date_to', '')
    search           = request.GET.get('q', '').strip()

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
            Q(issue_id__icontains=search) |
            Q(vehicle_number__icontains=search) |
            Q(depot__icontains=search) |
            Q(vehicle_model__icontains=search) |
            Q(issue__icontains=search) |
            Q(reported_by__username__icontains=search) |
            Q(reported_by__first_name__icontains=search) |
            Q(reported_by__last_name__icontains=search)
        )

    logs = qs.order_by('-issue_reported_date')
    total = logs.count()

    context = {
        'logs': logs,
        'total': total,
        'status_filter': status_filter,
        'severity_filter': severity_filter,
        'alarm_filter': alarm_filter,
        'date_from': date_from,
        'date_to': date_to,
        'search': search,
        'status_choices': BatteryInterventionLog._meta.get_field('status').choices,
        'severity_choices': BatteryInterventionLog._meta.get_field('severity').choices,
        'alarm_choices': BatteryInterventionLog.ALARM_TYPE_CHOICES,
    }
    return render(request, 'vehicle/battery_intervention_logs.html', context)
