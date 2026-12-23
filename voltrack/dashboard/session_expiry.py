"""What a background (fetch/AJAX) request gets when the user's session has ended.

Without this, an expired session makes Django answer a fetch() with a redirect to the sign-in page. The
browser follows it, the script receives HTML where it expected JSON, and the user sees "Something went
wrong" until they sign out and in again. Here those requests get a clear 401/403 JSON answer instead, which
dashboard/static/dashboard/js/session_guard.js turns into a "please sign in again" message.
"""
from urllib.parse import urlsplit

from django.conf import settings
from django.http import JsonResponse
from django.views.csrf import csrf_failure as default_csrf_failure

EXPIRED = "Your session has expired. Please sign in again."
REPLACED = "You were signed out because this account was signed in somewhere else. Please sign in again."
STALE_PAGE = "This page is out of date. Please reload it and try again."


def wants_json(request):
    """True for fetch/XHR calls, false for ordinary page loads."""
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    if "application/json" in request.headers.get("Accept", ""):
        return True
    return request.headers.get("Sec-Fetch-Mode", "navigate") not in ("navigate", "nested-navigate")


def expired_response(request, message=None):
    login = settings.LOGIN_URL
    response = JsonResponse({
        "success": False,
        "error": message or (REPLACED if getattr(request, "session_replaced", False) else EXPIRED),
        "session_expired": True,
        "login_url": login,
    }, status=401)
    response["Cache-Control"] = "no-store"
    return response


class SessionExpiryMiddleware:
    """Turns "redirect to the sign-in page" into a 401 JSON answer for background requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code in (301, 302, 303, 307, 308) and wants_json(request):
            path = urlsplit(response.get("Location", "")).path
            login = urlsplit(settings.LOGIN_URL).path
            if path.rstrip("/") == login.rstrip("/") and request.path.rstrip("/") != login.rstrip("/"):
                return expired_response(request)
        return response


def csrf_failure(request, reason=""):
    """A refused POST from a background request: say why, in words, instead of an HTML error page."""
    if not wants_json(request):
        return default_csrf_failure(request, reason=reason)
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        response = JsonResponse({"success": False, "error": STALE_PAGE, "stale_page": True}, status=403)
        response["Cache-Control"] = "no-store"
        return response
    return expired_response(request)
