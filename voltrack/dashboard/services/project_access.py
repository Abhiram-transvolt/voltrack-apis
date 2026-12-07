"""Access check for the ``?spv=`` query parameter.

Several JSON endpoints accept ``?spv=<project>`` so an AJAX caller can name the project
explicitly. Without a check, a user of one project could read another project's vehicles by
editing that parameter. ``spv_override_allowed`` rejects such requests with a 403 before the
view does any work.
"""
import functools
import logging

from django.http import JsonResponse

from dashboard.project_routing import normalize_project_code
from dashboard.services.rbacService import RBACService

logger = logging.getLogger(__name__)


def may_use_project_override(request):
    """True when the request has no ``?spv=``, it names the session's own project, or the user may use it."""
    override = request.GET.get("spv", "").strip()
    if not override:
        return True
    wanted = normalize_project_code(override) or override.upper()
    own = request.session.get("selected_project") if hasattr(request, "session") else None
    if own and wanted == (normalize_project_code(own) or str(own).upper()):
        return True
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_superuser", False):
        return True
    if user is not None and RBACService.can_access_project_url(user, override):
        return True
    logger.warning("?spv=%s refused for %s: no access to that project", override, user)
    return False


def spv_override_allowed(view):
    """Decorator: answer 403 JSON when ``?spv=`` names a project the user cannot access."""

    @functools.wraps(view)
    def wrapper(request, *args, **kwargs):
        if not may_use_project_override(request):
            return JsonResponse({"error": "You don't have access to this project."}, status=403)
        return view(request, *args, **kwargs)

    return wrapper
