from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Count
from battery.models import BatteryMaster
from dashboard.spv_registry import derived, projects_where

# Projects running swappable batteries: packs move between vehicles, so there is
# no stable per-vehicle battery master to record. These never have rows here, and
# the page says so rather than rendering empty scaffolding.
SWAPPABLE_PROJECTS = derived(lambda: projects_where('swappable_batteries'))


@login_required
def battery_master_list(request):
    """
    View to display Battery Master records with search and filter functionality
    """
    # Get selected project from session
    selected_project = request.session.get('selected_project', 'ULTRATECH')
    
    # Get filter parameters
    search_query = request.GET.get('search', '').strip()
    depot_filter = request.GET.get('depot', 'all')
    model_filter = request.GET.get('model', 'all')
    
    # Base queryset - filter by selected project (depot)
    queryset = BatteryMaster.objects.filter(depot=selected_project)
    
    # Apply search filter
    if search_query:
        queryset = queryset.filter(
            Q(registration_number__icontains=search_query) |
            Q(chassis_no__icontains=search_query) |
            Q(battery_pack_a__icontains=search_query) |
            Q(battery_pack_b__icontains=search_query) |
            Q(battery_pack_c__icontains=search_query) |
            Q(physical_check_pack_a__icontains=search_query) |
            Q(physical_check_pack_b__icontains=search_query) |
            Q(physical_check_pack_c__icontains=search_query) |
            Q(model__icontains=search_query) |
            Q(depot__icontains=search_query) |
            Q(manufacturer__icontains=search_query) |
            Q(chemistry__icontains=search_query)
        )
    
    # Apply depot filter
    if depot_filter != 'all':
        queryset = queryset.filter(depot=depot_filter)
    
    # Apply model filter
    if model_filter != 'all':
        queryset = queryset.filter(model=model_filter)
    
    # Get unique depots and models for filters (sorted and deduplicated)
    # Only show depots and models for the selected project
    depots = sorted(set(BatteryMaster.objects.filter(depot=selected_project).values_list('depot', flat=True).exclude(depot__isnull=True).exclude(depot='')))
    models = sorted(set(BatteryMaster.objects.filter(depot=selected_project).values_list('model', flat=True).exclude(model__isnull=True).exclude(model='')))
    
    # Get statistics for selected project only
    total_count = BatteryMaster.objects.filter(depot=selected_project).count()
    filtered_count = queryset.count()
    
    # Count vehicles by depot (for selected project)
    depot_counts = BatteryMaster.objects.filter(depot=selected_project).values('depot').annotate(count=Count('id')).order_by('-count')
    
    context = {
        'records': queryset,
        'total_count': total_count,
        'filtered_count': filtered_count,
        'depots': depots,
        'models': models,
        'depot_counts': depot_counts,
        'search_query': search_query,
        'depot_filter': depot_filter,
        'model_filter': model_filter,
        'selected_project': selected_project,
        # Drives the full-page empty state. Based on the unfiltered count, so a
        # search that matches nothing still keeps the filters and table on screen
        # (that case has its own in-table message).
        'has_any_records': total_count > 0,
        'is_swappable_project': selected_project in SWAPPABLE_PROJECTS,
        'status_choices': BatteryMaster._meta.get_field('status').choices,
    }

    return render(request, 'battery/admin/battery_master.html', context)
