"""
Dashboard context processors to make data available across all templates
"""

from .project_routing import (
    get_default_project_code,
    get_default_project_for_user,
    normalize_project_code,
    project_to_slug,
)
from .spv_registry import derived, projects_with


PROJECT_RENDER_GROUPS = {
    "show_iplt_links": derived(lambda: projects_with("iplt_links")),
    "show_globaltracker_links": derived(lambda: projects_with("globaltracker")),
}





def project_spv_context(request):
    """
    Context processor to inject selected project and its SPV list into all templates.
    VALIDATES PROJECT ACCESS using RBAC before allowing project selection.
    
    Makes available:
    - {{ selected_project }}: Currently selected project name (only if user has access)
    - {{ project_spv_list }}: List of SPVs for the selected project
    - {{ all_projects }}: List of all available projects
    """
    from .vendor_spv_list import VENDOR_SPV_LIST
    from .services.rbacService import RBACService

    # Start with session/default, ignoring URL for now
    selected_project = (
        normalize_project_code(request.session.get("selected_project"))
        or get_default_project_for_user(getattr(request, "user", None))
    )

    # NOW check if the URL is trying to override with a different project
    url_project = getattr(request, "project_code", None)
    if url_project and url_project != selected_project:
        # User is trying to switch projects via URL
        # Validate they have access to the URL project
        if request.user.is_authenticated and not request.user.is_superuser:
            if not RBACService.can_access_project_url(request.user, url_project):
                # Unauthorized attempt to access URL project
                print(f"[RBAC BLOCK] User {request.user.username} tried to access unauthorized project via URL: {url_project}")
                # Keep current project, don't allow the switch
            else:
                # User has access to URL project, allow the switch
                selected_project = url_project
        elif request.user.is_superuser:
            # Superusers can access any project
            selected_project = url_project
    elif not url_project and request.user.is_authenticated and not request.user.is_superuser:
        # No URL project specified, validate session project with RBAC
        if not RBACService.can_access_project_url(request.user, selected_project):
            print(f"[RBAC] User {request.user.username} tried to access unauthorized project: {selected_project}")
            selected_project = get_default_project_for_user(request.user)

    # Validate that selected project exists in the mapping
    if selected_project not in VENDOR_SPV_LIST:
        selected_project = get_default_project_code()

    # Assigning to the session marks it changed and makes the response rewrite it, so only do it on a real change.
    if request.session.get("selected_project") != selected_project:
        request.session["selected_project"] = selected_project

    # Get SPV list for selected project
    spv_list = VENDOR_SPV_LIST.get(selected_project, [])
    project_slug = project_to_slug(selected_project)
    project_render_flags = {
        flag_name: selected_project in project_codes
        for flag_name, project_codes in PROJECT_RENDER_GROUPS.items()
    }

    return {
        "selected_project": selected_project,
        "selected_project_slug": project_slug,
        "project_url_prefix": f"/{project_slug}",
        "project_spv_list": spv_list,
        "all_projects": list(VENDOR_SPV_LIST.keys()),
        "project_render_flags": project_render_flags,
        **project_render_flags,
    }


def rbac_context(request):
    """
    Context processor to inject RBAC data based on user's group and selected project.
    Provides current user's group and the group's affiliated projects and pages.

    Makes available:
    - {{ user_group }}: Current user's assigned group
    - {{ user_projects }}: List of projects accessible to user's group
    - {{ user_project_ids }}: List of project IDs accessible to user's group
    - {{ user_pages }}: List of pages accessible to user's group
    - {{ user_page_codes }}: Set of page codes accessible to user's group (across all projects)
    - {{ selected_project_pages }}: List of pages accessible for the currently selected project
    - {{ selected_project_page_codes }}: Set of page codes for currently selected project (for sidebar)
    """
    if not request.user.is_authenticated:
        return {
            "user_group": None,
            "user_projects": [],
            "user_project_ids": [],
            "user_pages": [],
            "user_page_codes": set(),
            "selected_project_page_codes": set(),
        }

    try:
        from .services.rbacService import RBACService

        # Read once per user per few minutes (see RBACService.get_context_bundle), not on every request.
        bundle = RBACService.get_context_bundle(request.user)
        user_group = bundle["group"]

        if bundle["state"] in ("none", "no_group"):
            # No profile, or not assigned to any group
            return {
                "user_group": None,
                "user_projects": [],
                "user_project_ids": [],
                "user_pages": [],
                "user_page_codes": set(),
                "selected_project_page_codes": set(),
            }

        if bundle["state"] == "no_access":
            # Group exists but no access configuration
            return {
                "user_group": user_group,
                "user_projects": [],
                "user_project_ids": [],
                "user_pages": [],
                "user_page_codes": set(),
                "selected_project_page_codes": set(),
            }

        user_projects = bundle["projects"]
        user_pages = bundle["pages"]

        # Extract IDs and codes for easy template checks
        user_project_ids = list(bundle["project_ids"])
        user_page_codes = set(bundle["page_codes"])

        # Get currently selected project and its page codes
        selected_project_code = (
            getattr(request, "project_code", None)
            or normalize_project_code(request.session.get("selected_project"))
            or get_default_project_for_user(request.user)
        )

        # Create list of accessible project codes/names for easy template checking
        user_project_codes = list(bundle["project_codes"])

        # Verify selected project is in user's accessible projects; if not, fall
        # back to one the user actually has (not the global default).
        if selected_project_code not in user_project_codes:
            selected_project_code = get_default_project_for_user(request.user)
        
        # For now, show all page codes for selected project
        # In future, this can be made project-specific if needed
        selected_project_page_codes = user_page_codes
        
        # Groups allowed to see the efficiency / energy-consumption KPI.
        # Normalised (case, underscores, spacing) so "BFI CORE", "BFI_CORE",
        # "bfi core" etc. all match — comparing raw names in templates has
        # already caused headings to silently disappear for some groups.
        group_name_norm = " ".join((user_group.name or "").upper().replace("_", " ").replace("-", " ").split())
        show_efficiency_kpi = group_name_norm in ("BFI", "BFI CORE", "SR FINANCE")

        return {
            "user_group": user_group,
            "user_group_name": user_group.name,
            "show_efficiency_kpi": show_efficiency_kpi,
            "user_projects": user_projects,
            "user_project_ids": user_project_ids,
            "user_project_codes": user_project_codes,
            "user_pages": user_pages,
            "user_page_codes": user_page_codes,
            "selected_project_page_codes": selected_project_page_codes,
            "selected_project": selected_project_code,
        }
        
    except Exception as e:
        # If profile doesn't exist or any error occurs, return empty context
        print(f"Error in rbac_context: {e}")
        import traceback
        traceback.print_exc()
        return {
            "user_group": None,
            "user_projects": [],
            "user_project_ids": [],
            "user_pages": [],
            "user_page_codes": set(),
            "selected_project_page_codes": set(),
        }

    