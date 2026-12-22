from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Count
from battery.models import BatterySwapHistory
from dashboard.spv_registry import derived, projects_where

# Projects running swappable batteries. Kept in sync with battery_master so both
# pages classify a project the same way.
SWAPPABLE_PROJECTS = derived(lambda: projects_where('swappable_batteries'))


@login_required
def battery_swap_history_list(request):
    """
    View to display Battery Swap History records with search and filter functionality
    """
    # Get selected project from session
    selected_project = request.session.get('selected_project', 'ULTRATECH')
    
    # Get filter parameters
    search_query = request.GET.get('search', '').strip()
    location_filter = request.GET.get('location', 'all')
    bus_model_filter = request.GET.get('bus_model', 'all')
    supplier_filter = request.GET.get('supplier', 'all')
    
    # Base queryset - filter by selected project (location)
    queryset = BatterySwapHistory.objects.filter(location=selected_project)
    
    # Apply search filter
    if search_query:
        queryset = queryset.filter(
            Q(vehicle_no__icontains=search_query) |
            Q(new_serial_number__icontains=search_query) |
            Q(old_serial_number__icontains=search_query) |
            Q(part_no__icontains=search_query) |
            Q(pack_no__icontains=search_query) |
            Q(supplier_name__icontains=search_query) |
            Q(bus_model__icontains=search_query) |
            Q(location__icontains=search_query)
        )
    
    # Apply location filter
    if location_filter != 'all':
        queryset = queryset.filter(location=location_filter)
    
    # Apply bus model filter
    if bus_model_filter != 'all':
        queryset = queryset.filter(bus_model=bus_model_filter)
    
    # Apply supplier filter
    if supplier_filter != 'all':
        queryset = queryset.filter(supplier_name=supplier_filter)
    
    # Get unique values for filters (sorted and deduplicated)
    # Only show values for the selected project
    locations = sorted(set(BatterySwapHistory.objects.filter(location=selected_project).values_list('location', flat=True).exclude(location__isnull=True).exclude(location='')))
    bus_models = sorted(set(BatterySwapHistory.objects.filter(location=selected_project).values_list('bus_model', flat=True).exclude(bus_model__isnull=True).exclude(bus_model='')))
    suppliers = sorted(set(BatterySwapHistory.objects.filter(location=selected_project).values_list('supplier_name', flat=True).exclude(supplier_name__isnull=True).exclude(supplier_name='')))
    
    # Get statistics for selected project only
    total_count = BatterySwapHistory.objects.filter(location=selected_project).count()
    filtered_count = queryset.count()
    
    # Count swaps by location (for selected project)
    location_counts = BatterySwapHistory.objects.filter(location=selected_project).values('location').annotate(count=Count('id')).order_by('-count')[:5]
    
    # Count swaps by supplier (for selected project)
    supplier_counts = BatterySwapHistory.objects.filter(location=selected_project).values('supplier_name').annotate(count=Count('id')).order_by('-count')[:5]
    
    context = {
        'records': queryset,
        'total_count': total_count,
        'filtered_count': filtered_count,
        'locations': locations,
        'bus_models': bus_models,
        'suppliers': suppliers,
        'location_counts': location_counts,
        'supplier_counts': supplier_counts,
        'search_query': search_query,
        'location_filter': location_filter,
        'bus_model_filter': bus_model_filter,
        'supplier_filter': supplier_filter,
        'selected_project': selected_project,
        # Drives the full-page empty state. Based on the unfiltered count, so a
        # search that matches nothing still keeps the filters and table on screen
        # (that case has its own in-table message).
        'has_any_records': total_count > 0,
        'is_swappable_project': selected_project in SWAPPABLE_PROJECTS,
    }
    
    return render(request, 'battery/admin/battery_swap_history.html', context)
