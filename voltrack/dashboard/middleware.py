import time
from django.utils.deprecation import MiddlewareMixin
from dashboard.models.user_action_log import UserActionLog
from django.http import HttpResponseForbidden
from dashboard.models import ProjectPage
from dashboard.models import RolePage
from dashboard.models import Project
from django.shortcuts import get_object_or_404

class UserActionLoggerMiddleware(MiddlewareMixin):
    """
    Middleware to log all authenticated user actions.
    Captures request details, timing, and response status.
    """

    # Paths to exclude from logging
    EXCLUDED_PATHS = [
        '/static/',
        '/media/',
        '/favicon.ico',
        '/admin/jsi18n/',  # Django admin i18n
    ]

    # Methods to exclude (typically exclude OPTIONS for CORS preflight)
    EXCLUDED_METHODS = ['OPTIONS']

    def process_request(self, request):
        """
        Called before the view. Store the start time.
        """
        request._action_log_start_time = time.time()
        return None

    def process_response(self, request, response):
        """
        Called after the view. Log the action if authenticated.
        """
        # Skip if no start time (shouldn't happen)
        if not hasattr(request, '_action_log_start_time'):
            return response

        # Skip excluded paths
        if any(request.path.startswith(path) for path in self.EXCLUDED_PATHS):
            return response

        # Skip excluded methods
        if request.method in self.EXCLUDED_METHODS:
            return response

        # Only log authenticated users
        if not request.user.is_authenticated:
            return response

        # Calculate duration
        duration_ms = int((time.time() - request._action_log_start_time) * 1000)

        # Get session information
        session_id = request.session.session_key or ''
        
        # Calculate session duration (time since session was created)
        session_duration = None
        if hasattr(request.session, 'get'):
            session_start = request.session.get('session_start_time')
            if session_start:
                session_duration = int(time.time() - session_start)
            else:
                # Set session start time if not present
                request.session['session_start_time'] = time.time()
                session_duration = 0

        # Get user role (you may need to adjust this based on your user model)
        role = self._get_user_role(request.user)

        # Get IP address
        ip_address = self._get_client_ip(request)

        # Determine section and action
        section, action = self._extract_section_and_action(request)

        try:
            # Create log entry (non-blocking in production, consider async)
            UserActionLog.objects.create(
                user=request.user,
                role=role,
                ip_address=ip_address,
                user_agent=request.META.get('HTTP_USER_AGENT', '')[:2000],  # Limit length
                session_id=session_id,
                section=section,
                action=action,
                path=request.path,
                method=request.method,
                response_status=response.status_code,
                duration_ms=duration_ms,
                session_duration=session_duration,
            )
        except Exception as e:
            # Don't let logging errors break the application
            # In production, you might want to log this error elsewhere
            if hasattr(request, 'user') and request.user.is_superuser:
                print(f"[UserActionLogger] Error logging action: {e}")

        return response

    def _get_client_ip(self, request):
        """
        Extract the client IP address from the request.
        Handles proxies and load balancers.
        """
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

    def _get_user_role(self, user):
        """
        Extract user role. Adjust this based on your user model.
        Examples:
        - If using groups: user.groups.first().name
        - If using custom profile: user.profile.role
        - If using is_staff/is_superuser: check flags
        """
        if user.is_superuser:
            return 'superuser'
        elif user.is_staff:
            return 'staff'
        elif hasattr(user, 'groups') and user.groups.exists():
            return user.groups.first().name
        else:
            return 'user'

    def _extract_section_and_action(self, request):
        """
        Extract section and action from the request.
        You can customize this logic based on your URL structure.
        """
        path = request.path.strip('/')
        path_parts = path.split('/')

        # Try to extract section from the first part of the path
        section = path_parts[0] if path_parts else 'root'
        
        # Create a readable action description
        if request.method == 'GET':
            action = f"View {section}"
        elif request.method == 'POST':
            action = f"Create/Update in {section}"
        elif request.method == 'PUT' or request.method == 'PATCH':
            action = f"Update {section}"
        elif request.method == 'DELETE':
            action = f"Delete from {section}"
        else:
            action = f"{request.method} {section}"

        # Limit lengths
        section = section[:100]
        action = action[:255]

        return section, action


class ProjectRBACMiddleware:
    """
    Middleware to enforce RBAC (Role-Based Access Control) for projects.
    Checks if the user has access to the requested page within their active project.
    """
    
    # URLs that should be excluded from RBAC checks
    EXCLUDED_PATHS = [
        '/admin/',
        '/static/',
        '/media/',
        '/favicon.ico',
        '/dashboard/project/set/',  # Allow project switching
        '/dashboard/api/',  # Allow API endpoints
        '/dashboard/login/',
        '/dashboard/logout/',
        '/dashboard/microsoft/',
    ]
    
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Skip RBAC for unauthenticated users
        if not request.user.is_authenticated:
            return self.get_response(request)

        # Skip RBAC for excluded paths
        if any(request.path.startswith(path) for path in self.EXCLUDED_PATHS):
            return self.get_response(request)

        # Skip RBAC if no active project (allow dashboard/project selection)
        project_id = request.session.get("active_project")
        if not project_id:
            return self.get_response(request)

        # Skip RBAC if resolver_match is not available yet
        if not hasattr(request, 'resolver_match') or request.resolver_match is None:
            return self.get_response(request)

        # Get the URL name (page code)
        page_code = request.resolver_match.url_name
        
        # Skip RBAC if no page code (shouldn't happen normally)
        if not page_code:
            return self.get_response(request)

        # Check if user has access to this page
        from dashboard.services.rbacService import RBACService
        
        if not RBACService.has_page_access(request.user, project_id, page_code):
            # Allow superusers and staff to bypass RBAC
            if request.user.is_superuser or request.user.is_staff:
                return self.get_response(request)
            
            return HttpResponseForbidden(
                "<h1>Access Denied</h1>"
                "<p>You do not have permission to access this page in the current project.</p>"
                "<p>Please contact your administrator if you believe this is an error.</p>"
            )

        return self.get_response(request)
