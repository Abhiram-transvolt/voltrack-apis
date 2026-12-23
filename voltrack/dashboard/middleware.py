import time
from urllib import request
from django.conf import settings
from dashboard import action_log_writer
from django.utils.deprecation import MiddlewareMixin
from dashboard.models.user_action_log import UserActionLog
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import render
from django.core.cache import cache
from datetime import timedelta
from django.contrib.auth import logout
from django.utils import timezone
from .project_routing import strip_project_prefix
from .utils import get_location
from django.http import JsonResponse
from django.shortcuts import redirect
from django.contrib import messages
from django.contrib.messages.storage.cookie import CookieStorage
from email_service.services.user_security_alert_service import UserSecurityAlertService

from .project_routing import (
    build_project_prefixed_path,
    get_default_project_code,
    get_default_project_for_user,
    is_project_scoped_match,
    normalize_project_code,
    project_to_slug,
    strip_project_prefix,
    user_can_access_project,
)

import logging
logger = logging.getLogger(__name__)

class ProjectURLMiddleware(MiddlewareMixin):
    """
    Keeps project selection in sync between the URL and the session.
    Also redirects legacy unprefixed business URLs to their project-prefixed form.
    """

    def process_view(self, request, view_func, view_args, view_kwargs):
        project_from_url = normalize_project_code(view_kwargs.get("project"))

        if view_kwargs.get("project") and not project_from_url:
            raise Http404("Unknown project")

        if project_from_url:
            view_kwargs.pop("project", None)
            request.project_code = project_from_url
            request.project_slug = project_to_slug(project_from_url)
            if request.session.get("selected_project") != project_from_url:
                request.session["selected_project"] = project_from_url
            return None

        # No project in the URL: use the session's project only if the user can
        # still access it, otherwise fall back to their first accessible project
        # (not the global default, which may be a project they lack).
        user = getattr(request, "user", None)
        session_project = normalize_project_code(request.session.get("selected_project"))
        if session_project and user_can_access_project(user, session_project):
            selected_project = session_project
        else:
            selected_project = get_default_project_for_user(user)
            if request.session.get("selected_project") != selected_project:
                request.session["selected_project"] = selected_project

        request.project_code = selected_project
        request.project_slug = project_to_slug(selected_project)

        if not is_project_scoped_match(getattr(request, "resolver_match", None)):
            return None

        target_url = build_project_prefixed_path(request.get_full_path(), selected_project)
        if target_url == request.get_full_path():
            return None

        response = HttpResponseRedirect(target_url)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            response.status_code = 307
        return response

class UserActionLoggerMiddleware(MiddlewareMixin):

    EXCLUDED_PREFIXES = (
        '/static/', '/media/', '/favicon.ico', '/admin/jsi18n/'
    )

    EXCLUDED_PATHS = (
        '/ultratech/livenotif/api/toasts/',
    )

    EXCLUDED_CONTAINS = (
        'heartbeat', 'metrics', 'poll', 'toast'
    )

    EXCLUDED_METHODS = ('OPTIONS',)

    IMPORTANT_API_PREFIXES = (
        '/api/auth/', '/api/user/',
    )

    # -------------------- REQUEST --------------------
    def process_request(self, request):
        request._action_log_start_time = time.time()
        return None

    # -------------------- RESPONSE --------------------
    def process_response(self, request, response):

        if not self._should_log(request, response):
            return response

        try:
            duration_ms = int((time.time() - request._action_log_start_time) * 1000)

            session_id = request.session.session_key or ''

            # Time since this session's previous request. Kept in the cache: writing it into the session
            # rewrote the session row (a database UPDATE) on every single page.
            activity_key = f"last_activity:{session_id}" if session_id else None
            last_activity = cache.get(activity_key) if activity_key else None
            if last_activity:
                session_duration = int(time.time() - last_activity)
            else:
                session_duration = 0

            if activity_key:
                cache.set(activity_key, time.time(), settings.SESSION_COOKIE_AGE)

            role = self._get_user_role(request.user)
            ip_address = self._get_client_ip(request) or "0.0.0.0"

            location_data = self._safe_get_location(ip_address)
            location = self._format_location(location_data)

            now = timezone.now()

            section, action = self._extract_section_and_action(request)

            # -------------------- RISK SIGNALS --------------------
            unusual_ip = bool(self._is_unusual_ip(request.user.id, ip_address))
            unusual_time = bool(self._is_unusual_time(request.user.id, now))
            long_gap = self._is_long_gap(request.user)
            outside_india = self._is_outside_india(location_data)
            odd_hour = self._is_odd_hour(now)
            unusual_behavior = self._is_unusual_behavior(request.user.id, section)

            # -------------------- RISK SCORE --------------------
            risk_score = self._calculate_risk(
                unusual_ip,
                unusual_time,
                long_gap,
                outside_india,
                odd_hour,
                unusual_behavior
            )

            # -------------------- ACTIONS --------------------
            if risk_score >= 80:
                return self._handle_high_risk(request, response, ip_address, risk_score, location)

            elif risk_score >= 60:
                request.session['step_up_auth'] = True

            elif risk_score >= 40:
                request.session['monitor'] = True

            # -------------------- LOG --------------------
            try:
                full_path_to_log = request.build_absolute_uri()[:500]
                logger.debug(f"DEBUG LOGGING ACTION: URL is {full_path_to_log}")
                log_fields = dict(
                    role=role,
                    ip_address=ip_address,
                    user_agent=request.META.get('HTTP_USER_AGENT', '')[:2000],
                    session_id=session_id,
                    section=section,
                    action=action,
                    path=full_path_to_log,
                    method=request.method,
                    response_status=response.status_code,
                    duration_ms=duration_ms,
                    session_duration=session_duration,
                    is_unusual_ip=unusual_ip,
                    is_unusual_time=unusual_time,
                    risk_score=risk_score,
                    location=location,
                )
                if getattr(settings, 'ACTION_LOG_ASYNC', False):
                    action_log_writer.enqueue({**log_fields, 'user_id': request.user.id})
                else:
                    UserActionLog.objects.create(user=request.user, **log_fields)
            except Exception as e:
                print("Logging failed:", e)

        except Exception as e:
            print("Middleware error:", e)

        return response

    # -------------------- HIGH RISK HANDLER --------------------
    def _handle_high_risk(self, request, response, ip_address, risk_score, location):

        # Avoid infinite loop
        if request.path.startswith("/login"):
            return response

        # Notify security team (throttled)
        try:
            cache_key = f"user_security_alert:{request.user.id}"
            if not cache.get(cache_key):
                cache.set(cache_key, True, timeout=900)
                UserSecurityAlertService().send_unusual_activity_alert(
                    request.user,
                    ip_address,
                    risk_score,
                    location,
                )
        except Exception as e:
            print("Security alert email failed:", e)

        # Kill session
        request.session.flush()

        # API vs Web handling
        if request.path.startswith("/api/"):
            return JsonResponse({"error": "Suspicious activity detected"}, status=403)

        # Add toast message via cookie storage after session flush
        try:
            storage = CookieStorage(request)
            storage.add(messages.ERROR, "Unusual behaviour detected. You have been logged out.")
            storage.update(response)
        except Exception as e:
            print("Toast message failed:", e)

        return response

    # -------------------- HELPERS --------------------

    def _safe_get_location(self, ip):
        try:
            return get_location(ip)
        except:
            return None

    def _format_location(self, location_data):
        if location_data:
            return ", ".join(filter(None, [
                location_data.get("city"),
                location_data.get("country"),
            ]))
        return "Unknown"

    def _get_client_ip(self, request):
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            return x_forwarded_for.split(',')[0].strip()
        return request.META.get('REMOTE_ADDR')

    def _get_user_role(self, user):
        if user.is_superuser:
            return 'superuser'
        elif user.is_staff:
            return 'staff'
        elif hasattr(user, 'groups') and user.groups.exists():
            return user.groups.first().name
        return 'user'

    def _extract_section_and_action(self, request):
        path = request.path.strip('/')
        parts = path.split('/')
        section = parts[0] if parts else 'root'

        # Try to find a meaningful resource name from the URL path
        resource = section.title()
        if len(parts) > 1:
            # Filter out numeric IDs and empty strings
            meaningful_parts = [p for p in parts[1:] if p and not p.isdigit()]
            if meaningful_parts:
                # Take the last meaningful part
                resource = meaningful_parts[-1].replace('-', ' ').replace('_', ' ').title()

        action_map = {
            "GET": f"View {resource}",
            "POST": f"Submit {resource} Form",
            "PUT": f"Update {resource}",
            "PATCH": f"Update {resource}",
            "DELETE": f"Delete {resource}",
        }

        action = action_map.get(request.method, f"{request.method} {resource}")
        return section[:100], action[:255]

    # -------------------- RISK SIGNALS --------------------

    def _is_unusual_ip(self, user_id, ip):
        if not ip:
            return False

        key = f"user_ips:{user_id}"
        known_ips = cache.get(key, set()) or set()

        if ip in known_ips:
            return False

        if len(known_ips) < 3:
            known_ips.add(ip)
            cache.set(key, known_ips, timeout=86400)
            return False

        return True

    def _is_unusual_time(self, user_id, now):
        key = f"user_time:{user_id}"
        buckets = cache.get(key, {}) or {}

        bucket = self._get_time_bucket(now.hour)
        buckets[bucket] = buckets.get(bucket, 0) + 1

        total = sum(buckets.values())
        cache.set(key, buckets, timeout=7 * 24 * 3600)

        if total < 10:
            return False

        return (buckets[bucket] / total) < 0.1

    def _get_time_bucket(self, hour):
        if 6 <= hour < 12:
            return "morning"
        elif 12 <= hour < 18:
            return "afternoon"
        elif 18 <= hour < 24:
            return "evening"
        return "night"

    def _is_long_gap(self, user):
        if not user.last_login:
            return False
        return (timezone.now() - user.last_login) > timedelta(days=10)

    def _is_outside_india(self, location_data):
        if not location_data:
            return False
        return "india" not in location_data.get("country", "").lower()

    def _is_odd_hour(self, now):
        return now.hour < 6 or now.hour >= 23

    def _is_unusual_behavior(self, user_id, section):
        key = f"user_behavior:{user_id}"
        data = cache.get(key, {}) or {}

        data[section] = data.get(section, 0) + 1
        total = sum(data.values())

        cache.set(key, data, timeout=7 * 24 * 3600)

        if total < 20:
            return False

        return (data[section] / total) < 0.05

    # -------------------- RISK ENGINE --------------------

    def _calculate_risk(
        self,
        unusual_ip,
        unusual_time,
        long_gap,
        outside_india,
        odd_hour,
        unusual_behavior
    ):
        score = 0

        if unusual_ip:
            score += 40
        if outside_india:
            score += 40
        if unusual_time:
            score += 25
        if long_gap:
            score += 20
        if unusual_behavior:
            score += 25
        if odd_hour:
            score += 10

        # combos
        if unusual_ip and outside_india:
            score += 20
        if unusual_ip and unusual_time:
            score += 10
        if long_gap and outside_india:
            score += 15

        return min(score, 100)

    # -------------------- FILTER --------------------

    def _should_log(self, request, response):

        if not hasattr(request, '_action_log_start_time'):
            return False

        if not request.user.is_authenticated:
            return False

        path = request.path

        if (
            path.startswith(self.EXCLUDED_PREFIXES)
            or path in self.EXCLUDED_PATHS
            or any(x in path for x in self.EXCLUDED_CONTAINS)
            or request.method in self.EXCLUDED_METHODS
        ):
            return False

        if '/api/' in path:
            return False

        content_type = response.get("Content-Type", "")
        return "text/html" in content_type or "application/json" in content_type
    
    
class ProjectRBACMiddleware(MiddlewareMixin):
    """
    Middleware to enforce RBAC (Role-Based Access Control) for projects.
    Runs AFTER ProjectURLMiddleware to validate project access.
    Prevents URL-based cross-project access by validating project_code against RBAC.
    """
    
    # URLs that should be excluded from RBAC checks
    EXCLUDED_PATHS = [
        '/admin/',
        '/static/',
        '/media/',
        '/favicon.ico',
        '/set-project/',
        '/api/',
        '/login/',
        '/logout/',
        '/microsoft/',
    ]
    
    def process_request(self, request):
        """
        Validate project access early, BEFORE view execution.
        BLOCKS all requests to projects the user doesn't have access to.
        NO BYPASSES - APPLIES TO EVERYONE INCLUDING SUPERUSERS.
        """
        # Skip RBAC for unauthenticated users
        if not request.user.is_authenticated:
            return None

        # Skip RBAC for excluded paths
        normalized_path = strip_project_prefix(request.path)
        if any(normalized_path.startswith(path) for path in self.EXCLUDED_PATHS):
            return None

        # Get project from URL
        project_code = getattr(request, "project_code", None)
        if not project_code:
            return None

        # Validate project access using RBAC service - APPLIES TO EVERYONE
        from dashboard.services.rbacService import RBACService
        
        if not RBACService.can_access_project_url(request.user, project_code):
            # BLOCK access - no exceptions, not even for superusers
            print(f"[RBAC BLOCK] User {request.user.username} blocked from accessing project: {project_code}")
            return render(
                request,
                "dashboard/auth/access_denied_page.html",
                status=403,
            )
        
        return None
    
    def process_view(self, request, view_func, view_args, view_kwargs):
        """
        Page-level RBAC enforcement at the view layer.

        ``process_request`` already blocked cross-project access; this stage
        additionally enforces that the user's group is granted the specific
        page (``Page.code``) behind the resolved URL, so a hidden menu entry
        cannot be reached by typing its address.

        NO BYPASSES -- superusers are held to their group's page grants exactly
        like everyone else (matching the sidebar, which gates links on
        ``'<code>' in user_page_codes`` with no superuser OR). A superuser with
        no group, or a group missing a code, is blocked from that page.
        """
        # Skip RBAC for unauthenticated users
        if not request.user.is_authenticated:
            return None

        # Skip RBAC if resolver_match is not available yet
        if not hasattr(request, 'resolver_match') or request.resolver_match is None:
            return None

        # Resolve the innermost app namespace. Project-prefixed URLs resolve to
        # "project_prefixed:battery" etc., so namespaces[-1] is the real app
        # namespace ("battery"); legacy unprefixed URLs resolve to just
        # "battery".
        namespaces = list(request.resolver_match.namespaces or [])
        namespace = namespaces[-1] if namespaces else None
        url_name = request.resolver_match.url_name
        if not url_name:
            return None

        # Skip RBAC if the matched view is not project-scoped.
        from .project_routing import (
            PROJECT_SCOPED_NAMESPACES,
            GLOBAL_DASHBOARD_URL_NAMES,
        )
        if namespace in PROJECT_SCOPED_NAMESPACES:
            pass
        elif namespace == "dashboard" and url_name not in GLOBAL_DASHBOARD_URL_NAMES:
            pass
        else:
            return None

        # Skip RBAC for excluded paths
        normalized_path = strip_project_prefix(request.path)
        if any(normalized_path.startswith(path) for path in self.EXCLUDED_PATHS):
            return None

        from django.conf import settings
        from dashboard.services.rbacService import RBACService
        from dashboard.rbac_pages import (
            resolve_page_code,
            is_page_rbac_allowlisted,
            is_superuser_only_view,
            page_code_requires_superuser,
        )

        def _deny(reason):
            print(
                f"[RBAC BLOCK] user={request.user.username} "
                f"view={namespace}:{url_name} path={request.path} reason={reason}"
            )
            return render(
                request,
                "dashboard/auth/access_denied_page.html",
                status=403,
            )

        # 1) Superuser-only maintenance screens -- applies to everyone.
        if is_superuser_only_view(namespace, url_name) and not request.user.is_superuser:
            return _deny("superuser-only view")

        # 2) Project access -- applies to everyone, including superusers.
        project_code = getattr(request, "project_code", None)
        if project_code and not RBACService.can_access_project_url(request.user, project_code):
            return _deny(f"no access to project {project_code}")

        page_code = resolve_page_code(namespace, url_name)

        # 3) Administration section -- requires BOTH superadmin status AND the
        #    group page grant. No superuser bypass; a superadmin whose group was
        #    not granted the admin page is still blocked here.
        if page_code and page_code_requires_superuser(page_code):
            if not request.user.is_superuser:
                return _deny(f"admin page {page_code} requires superadmin status")
            if not RBACService.can_access_page(request.user, page_code):
                return _deny(f"admin page {page_code} not granted to group")
            return None

        # 4) Page-code grant -- applies to everyone, superusers included.
        if page_code:
            if not RBACService.can_access_page(request.user, page_code):
                return _deny(f"missing page code {page_code}")
            return None

        if is_page_rbac_allowlisted(namespace, url_name):
            return None

        # Unknown project-scoped view -- not in the registry.
        if getattr(settings, "RBAC_STRICT_PAGE_ENFORCEMENT", False):
            return _deny("unmapped project-scoped view (strict mode)")

        logger.warning(
            "[RBAC] unmapped project-scoped view %s:%s (path=%s) - allowed; "
            "add it to dashboard/rbac_pages.py",
            namespace, url_name, request.path,
        )
        return None

class SingleSessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        # 🔥 Only run if user is authenticated
        if request.user.is_authenticated:

            cache_key = f"user_session:{request.user.id}"

            active_session = None
            redis_ok = True

            # 🔥 SAFE REDIS ACCESS
            try:
                active_session = cache.get(cache_key)
            except Exception as e:
                redis_ok = False
                logger.error(f"Redis unavailable in SingleSessionMiddleware: {e}")

            current_session = request.session.session_key

            logger.debug(
                f"[SingleSession] user={request.user.id} "
                f"current={current_session} active={active_session} redis_ok={redis_ok}"
            )

            # 🔥 ONLY enforce if:
            # 1. Redis is working
            # 2. active session exists
            # 3. current session key is known (not None — lazy sessions may not have a key yet)
            # 4. session mismatch
            if redis_ok and active_session and current_session and active_session != current_session:
                logger.warning(
                    f"Session mismatch detected → logging out user {request.user.id}"
                )
                logout(request)
                request.session_replaced = True     # lets the "session ended" message say why

        return self.get_response(request)