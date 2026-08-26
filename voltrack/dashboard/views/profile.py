from django.shortcuts import render, redirect
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.views.decorators.http import require_POST


@login_required
def profile(request):
    """User profile view"""
    from ..models import UserProfile

    profile, created = UserProfile.objects.get_or_create(user=request.user)

    context = {"user": request.user, "title": "Profile - Voltrack"}
    return render(request, "dashboard/profile.html", context)


@login_required
@staff_member_required
@require_POST
def clear_redis_cache(request):
    """Superuser/admin-only: clear the dashboard KPI cache so the next
    dashboard load recomputes from scratch (via the existing on-demand
    background refresh in dashboard/views/dashboard.py)."""
    from ..services.dashboard_cache_service import clear_dashboard_cache

    clear_dashboard_cache()
    return redirect(f"{reverse('dashboard:profile')}?cache_cleared=1")
