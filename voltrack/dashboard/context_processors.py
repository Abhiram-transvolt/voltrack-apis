"""
Dashboard context processors to make data available across all templates
"""

from .services.rbacService import RBACService


def depot_list(request):
    """
    Context processor to inject depot list into all templates.
    Makes the depots list available in all templates as {{ depots }}
    """
    depots = [
        "All",
        "MBMT",
        "UMT",
        "Dhar",
        "Dhule",
        "Pune",
        "Delhi",
        "Pitampur",
        "Baggad",
        "Indore",
    ]

    return {
        "depots": depots,
    }


def project_spv_context(request):
    """
    Context processor to inject selected project and its SPV list into all templates.
    Makes available:
    - {{ selected_project }}: Currently selected project name
    - {{ project_spv_list }}: List of SPVs for the selected project
    - {{ all_projects }}: List of all available projects
    """
    from .vendor_spv_list import VENDOR_SPV_LIST

    # Get selected project from session (default to ULTRATECH)
    selected_project = request.session.get("selected_project", "ULTRATECH")

    # Validate that selected project exists in the mapping
    if selected_project not in VENDOR_SPV_LIST:
        selected_project = "ULTRATECH"
        request.session["selected_project"] = selected_project

    # Get SPV list for selected project
    spv_list = VENDOR_SPV_LIST.get(selected_project, [])

    return {
        "selected_project": selected_project,
        "project_spv_list": spv_list,
        "all_projects": list(VENDOR_SPV_LIST.keys()),
    }


def rbac_context(request):
    """
    Context processor to inject RBAC data (projects, active project, accessible pages)
    into all templates for authenticated users.

    TEMPORARILY DISABLED - Run migrations first to update UserProjectRole schema
    """
    if not request.user.is_authenticated:
        return {}

    # TEMPORARY: Return empty data until migrations are run
    return {
        "user_projects": [],
        "active_project": None,
        "accessible_pages": [],
        "accessible_page_codes": set(),
    }

    # # COMMENTED OUT UNTIL MIGRATIONS ARE RUN
    # # Get user's accessible projects
    # user_projects = RBACService.get_user_projects(request.user)
    #
    # # Get active project
    # active_project = RBACService.get_active_project(request)
    #
    # # If no active project but user has projects, set the first one
    # if not active_project and user_projects.exists():
    #     active_project = user_projects.first()
    #     request.session["active_project"] = active_project.id
    #
    # # Get accessible pages for the active project
    # accessible_pages = []
    # if active_project:
    #     accessible_pages = RBACService.get_accessible_pages(
    #         request.user,
    #         active_project.id
    #     )
    #
    # return {
    #     "user_projects": user_projects,
    #     "active_project": active_project,
    #     "accessible_pages": accessible_pages,
    # }
