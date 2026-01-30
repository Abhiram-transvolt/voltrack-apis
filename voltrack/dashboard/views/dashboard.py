from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from ..services.rbacService import RBACService


@login_required
def dashboard(request):
    """Dashboard view that uses the base template
    
    TEMPORARILY USING EMPTY DATA - Run migrations first to update UserProjectRole schema
    """
    # TEMPORARY: Use empty data until migrations are run
    context = {
        "user": request.user,
        "title": "Dashboard - VolTrack",
        "user_projects": [],
        "active_project": None,
        "accessible_pages": [],
        "accessible_page_codes": set(),
    }
    return render(request, "dashboard/dashboard.html", context)
    
    # # COMMENTED OUT UNTIL MIGRATIONS ARE RUN
    # # Get user's projects and active project (also available via context processor)
    # user_projects = RBACService.get_user_projects(request.user)
    # active_project = RBACService.get_active_project(request)
    # 
    # # Get accessible pages for the active project
    # accessible_pages = []
    # accessible_page_codes = set()
    # if active_project:
    #     accessible_pages = RBACService.get_accessible_pages(
    #         request.user,
    #         active_project.id
    #     )
    #     accessible_page_codes = set(accessible_pages.values_list('code', flat=True))
    # 
    # context = {
    #     "user": request.user,
    #     "title": "Dashboard - VolTrack",
    #     "user_projects": user_projects,
    #     "active_project": active_project,
    #     "accessible_pages": accessible_pages,
    #     "accessible_page_codes": accessible_page_codes,
    # }
    # return render(request, "dashboard/dashboard.html", context)
