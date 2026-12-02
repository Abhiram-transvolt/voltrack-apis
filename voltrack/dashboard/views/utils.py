from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from ..vendor_spv_list import VENDOR_SPV_LIST
from ..project_routing import build_project_prefixed_path, project_to_slug
from django.contrib.auth import login
from django.core.cache import cache
from django.contrib.sessions.models import Session
from ..services.otpservice import OTPService


def generate_otp():
    """Generate a 6-digit OTP.

    Kept as a thin wrapper, not a second implementation: OTPService.generate_otp
    is the one place OTP generation is defined (dashboard/services/otpservice.py).
    """
    return OTPService.generate_otp()


# (path fragment, query parameters that must not follow the user to another project)
PROJECT_SCOPED_QUERY_PARAMS = (
    ("/vehicle/alerts", ("dtc_code",)),             # DTC Alarms: ?dtc_code=<unified code>
    ("/vehicle/dtc-guide", ("code", "q")),          # DTC Resolution Guide: ?code=<code>&q=<search>
)


@login_required
@require_POST
def set_project(request):
    """
    API endpoint to set the active project in user's session.
    VALIDATES PROJECT ACCESS using RBAC before allowing project switch.

    POST Parameters:
        project (str): Project name from VENDOR_SPV_LIST keys

    Returns:
        JSON: {success: bool, project: str, spv_list: list}
    """
    project = request.POST.get("project", "").strip()

    if not project:
        return JsonResponse(
            {"success": False, "error": "Project name is required"}, status=400
        )

    # Allow for small casing/format differences (e.g. Starcement vs STAR_CEMENT)
    from ..project_routing import normalize_project_code
    project = normalize_project_code(project) or project

    if project not in VENDOR_SPV_LIST:
        return JsonResponse(
            {"success": False, "error": f"Invalid project: {project}"}, status=400
        )

    # RBAC CHECK: Validate user has access to the requested project
    from dashboard.services.rbacService import RBACService
    
    if not request.user.is_superuser:
        if not RBACService.can_access_project_url(request.user, project):
            # Log unauthorized attempt
            print(f"[RBAC VIOLATION] User {request.user.username} attempted unauthorized project switch to: {project}")
            return JsonResponse(
                {"success": False, "error": "You do not have access to this project."}, 
                status=403
            )

    # Store project in session
    request.session["selected_project"] = project

    current_path = request.POST.get("next", "").strip() or request.META.get(
        "HTTP_REFERER", ""
    )
    
    # Remove 'page' parameter when switching projects to prevent carrying over pagination
    from urllib.parse import urlparse, urlencode, parse_qs, urlunparse
    parsed_url = urlparse(current_path)
    query_params = parse_qs(parsed_url.query)
    if 'page' in query_params:
        del query_params['page']
    # A DTC code (or a search on one) belongs to the project it was looked up in: carrying it over would
    # open the other project already narrowed to it. Only the DTC pages' own parameters are dropped.
    for path_part, params in PROJECT_SCOPED_QUERY_PARAMS:
        if path_part in parsed_url.path:
            for name in params:
                query_params.pop(name, None)
    new_query = urlencode(query_params, doseq=True)
    current_path = urlunparse(parsed_url._replace(query=new_query))

    redirect_url = build_project_prefixed_path(current_path, project)

    return JsonResponse(
        {
            "success": True,
            "project": project,
            "project_slug": project_to_slug(project),
            "spv_list": VENDOR_SPV_LIST[project],
            "redirect_url": redirect_url,
        }
    )

def session_login(request, user):
    cache_key = f"user_session:{user.id}"

    old_session = cache.get(cache_key)
    if old_session:
        Session.objects.filter(session_key=old_session).delete()

    login(request, user)

    # Force Django to create & persist the session so session_key is never None
    request.session.save()

    cache.set(
        cache_key,
        request.session.session_key,
        timeout=request.session.get_expiry_age()
    )