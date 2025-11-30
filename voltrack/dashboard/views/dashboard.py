from django.shortcuts import render
from django.contrib.auth.decorators import login_required


@login_required
def dashboard(request):
    """Dashboard view that uses the base template"""
    context = {
        "user": request.user,
        "title": "Dashboard - VolTrack",
    }
    return render(request, "dashboard/dashboard.html", context)
