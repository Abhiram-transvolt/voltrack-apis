from django.contrib.auth.decorators import login_required
from django.db.models import Q, Count
from django.shortcuts import render

from battery.models import ChargerMaster


@login_required
def charger_master_list(request):
	"""
	View to display Charger Master records with search and filter functionality.
	"""
	search_query = request.GET.get('search', '').strip()
	depot_filter = request.GET.get('depot', 'all')
	oem_filter = request.GET.get('oem', 'all')

	queryset = ChargerMaster.objects.all()

	if search_query:
		queryset = queryset.filter(
			Q(charger_serial_number__icontains=search_query)
			| Q(charger_oem__icontains=search_query)
			| Q(billing_entity__icontains=search_query)
			| Q(depot__icontains=search_query)
		)

	if depot_filter != 'all':
		queryset = queryset.filter(depot=depot_filter)

	if oem_filter != 'all':
		queryset = queryset.filter(charger_oem=oem_filter)

	depots = sorted(
		set(
			ChargerMaster.objects.values_list('depot', flat=True)
			.exclude(depot__isnull=True)
			.exclude(depot='')
		)
	)
	oems = sorted(
		set(
			ChargerMaster.objects.values_list('charger_oem', flat=True)
			.exclude(charger_oem__isnull=True)
			.exclude(charger_oem='')
		)
	)

	total_count = ChargerMaster.objects.count()
	filtered_count = queryset.count()

	depot_counts = (
		ChargerMaster.objects.values('depot')
		.annotate(count=Count('id'))
		.order_by('-count')
	)

	context = {
		'records': queryset,
		'total_count': total_count,
		'filtered_count': filtered_count,
		'depots': depots,
		'oems': oems,
		'depot_counts': depot_counts,
		'search_query': search_query,
		'depot_filter': depot_filter,
		'oem_filter': oem_filter,
	}

	return render(request, 'battery/admin/charger_master.html', context)
