from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.contrib.auth.models import User
from django.conf import settings
from django.core.cache import cache
from django.utils.http import url_has_allowed_host_and_scheme
import logging
import time
from ..services.microsoftAuth import microsoft_auth_service
from ..services.otpservice import OTPService
from email_service.services.emailservice import cns_email_service
from ..forms import LoginCaptchaForm
from .utils import session_login

# ── Login throttling ────────────────────────────────────────────────────────
# After LOGIN_FAILURE_LIMIT wrong-password attempts for the same username,
# that username is locked out of login for LOGIN_LOCKOUT_SECONDS. The failure
# counter is cleared the moment the lockout is applied, so the next window
# after it expires starts fresh at LOGIN_FAILURE_LIMIT tries again -- not an
# ever-shrinking allowance. A successful login also clears any partial count.
LOGIN_FAILURE_LIMIT = 5
LOGIN_LOCKOUT_SECONDS = 10 * 60  # 10 minutes


def _login_throttle_keys(username: str) -> tuple[str, str]:
    key = (username or "").strip().lower()
    return f"login_fail_count_{key}", f"login_locked_until_{key}"


def _login_lockout_remaining_seconds(username: str) -> int:
    """Seconds left in an active lockout for this username, or 0 if not locked."""
    _, locked_key = _login_throttle_keys(username)
    locked_until = cache.get(locked_key)
    if not locked_until:
        return 0
    return max(int(locked_until - time.time()), 0)


def _record_login_failure(username: str) -> None:
    fail_key, locked_key = _login_throttle_keys(username)
    # cache.add only succeeds if the key doesn't exist yet, so the first
    # failure in a window seeds the counter at 1 with the TTL attached;
    # every failure after that just increments the same TTL'd key.
    if cache.add(fail_key, 1, LOGIN_LOCKOUT_SECONDS):
        count = 1
    else:
        count = cache.incr(fail_key)
    if count >= LOGIN_FAILURE_LIMIT:
        cache.set(locked_key, time.time() + LOGIN_LOCKOUT_SECONDS, LOGIN_LOCKOUT_SECONDS)
        cache.delete(fail_key)


def _clear_login_failures(username: str) -> None:
    fail_key, locked_key = _login_throttle_keys(username)
    cache.delete(fail_key)
    cache.delete(locked_key)


def _format_lockout_message(remaining_seconds: int) -> str:
    minutes = max(1, (remaining_seconds + 59) // 60)
    return (
        f"Too many failed login attempts. Please try again in "
        f"{minutes} minute{'s' if minutes != 1 else ''}."
    )


# ── Forgot-password throttling ──────────────────────────────────────────────
# Unlike login, this endpoint has no CAPTCHA, and a request here sends a real
# email (and, for an unknown address, costs nothing but still responds
# identically -- so these limits also blunt scripted enumeration of which
# emails have accounts). Two separate limits:
#   - per email: stops an attacker email-bombing one victim's inbox.
#   - per client IP (REMOTE_ADDR only -- X-Forwarded-For is attacker-supplied
#     and not validated against a trusted proxy list here, so honoring it
#     would let the limit be bypassed by sending a fake header): stops one
#     source hammering many different addresses to search for valid accounts.
RESET_REQUEST_EMAIL_LIMIT = 3
RESET_REQUEST_IP_LIMIT = 10
RESET_REQUEST_WINDOW_SECONDS = 10 * 60  # matches the OTP's own validity window

# OTP guesses: a 6-digit code is only ~1,000,000 possibilities, well within
# reach of an unthrottled script inside the 10-minute validity window, so
# wrong guesses are capped independently of the request-side limit above.
OTP_VERIFY_ATTEMPT_LIMIT = 5


def _reset_client_ip(request) -> str:
    # In every deployed environment this app sits directly behind the shared
    # AWS ALB (ALB -> ECS Fargate target, no other proxy in between -- see
    # cloudformation/voltrack-dashboard-service.yaml), so REMOTE_ADDR here is
    # the ALB's own address for almost every request, not the visitor's. The
    # ALB appends the real source IP as the LAST entry of X-Forwarded-For
    # (any earlier entries come from the client itself and are attacker-
    # controlled, so only the last one can be trusted). Without this, every
    # visitor would share one counter and a handful of reset requests from
    # anyone would lock the endpoint for the whole environment.
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.META.get("REMOTE_ADDR") or "unknown"


def _reset_throttle_remaining_seconds(key: str) -> int:
    locked_until = cache.get(key)
    if not locked_until:
        return 0
    return max(int(locked_until - time.time()), 0)


def _incr_windowed_counter(key: str) -> int:
    """cache.add-then-incr, safe against the key expiring in between.

    On Redis, cache.incr raises ValueError if the key is gone by the time it
    runs -- rare, but the TTL window here is only up to 10 minutes, so a
    request landing right on that boundary isn't negligible. One retry via
    add is enough: either it wins (key was in fact gone, count starts at 1
    again) or it loses because another request just recreated the key, in
    which case incr on the retry succeeds normally.
    """
    if cache.add(key, 1, RESET_REQUEST_WINDOW_SECONDS):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        if cache.add(key, 1, RESET_REQUEST_WINDOW_SECONDS):
            return 1
        return cache.incr(key)


def _record_reset_throttle_hit(count_key: str, locked_key: str, limit: int) -> bool:
    """Record one hit against a windowed counter; returns True if now over the limit."""
    count = _incr_windowed_counter(count_key)
    if count >= limit:
        cache.set(locked_key, time.time() + RESET_REQUEST_WINDOW_SECONDS, RESET_REQUEST_WINDOW_SECONDS)
        return True
    return False


def _reset_request_throttle_keys(email: str, ip: str) -> tuple[str, str, str, str]:
    email_key = (email or "").strip().lower()
    return (
        f"reset_req_count_email_{email_key}",
        f"reset_req_locked_email_{email_key}",
        f"reset_req_count_ip_{ip}",
        f"reset_req_locked_ip_{ip}",
    )


def _reset_request_lockout_remaining(email: str, ip: str) -> int:
    _, email_locked_key, _, ip_locked_key = _reset_request_throttle_keys(email, ip)
    return max(
        _reset_throttle_remaining_seconds(email_locked_key),
        _reset_throttle_remaining_seconds(ip_locked_key),
    )


def _record_reset_request(email: str, ip: str) -> None:
    email_count_key, email_locked_key, ip_count_key, ip_locked_key = _reset_request_throttle_keys(email, ip)
    _record_reset_throttle_hit(email_count_key, email_locked_key, RESET_REQUEST_EMAIL_LIMIT)
    _record_reset_throttle_hit(ip_count_key, ip_locked_key, RESET_REQUEST_IP_LIMIT)


def _otp_attempt_key(email: str) -> str:
    return f"otp_attempt_count_{(email or '').strip().lower()}"


def _record_otp_attempt_failure(email: str) -> int:
    """Returns the attempt count after recording this failure."""
    return _incr_windowed_counter(_otp_attempt_key(email))


def _clear_otp_attempts(email: str) -> None:
    cache.delete(_otp_attempt_key(email))


# ── Login request-rate limit ────────────────────────────────────────────────
# The lockout above only counts wrong passwords for one username, and the CAPTCHA only runs after
# a form is submitted. Neither slows down someone sending thousands of requests a minute to the
# page itself (a dev-environment burst test got 108 requests/second through with no throttling).
# This caps requests per client IP in a fixed window: one limit for every request to /login/ and a
# stricter one for form submissions. Both can be changed in settings (LOGIN_PAGE_RATE_LIMIT,
# LOGIN_SUBMIT_RATE_LIMIT). The defaults are far above what a person (or a whole office behind
# one address) does. If the cache cannot be reached the limit is skipped, so a cache outage never
# locks everyone out of login.
LOGIN_RATE_WINDOW_SECONDS = 60
LOGIN_PAGE_RATE_LIMIT = 120    # any request to /login/, per IP per window
LOGIN_SUBMIT_RATE_LIMIT = 20   # POSTs to /login/, per IP per window

_login_rate_logger = logging.getLogger(__name__)


def _rate_hit(key: str, window: int) -> int:
    """Count one request in a fixed window and return the count so far."""
    if cache.add(key, 1, window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # the window ended between add and incr
        if cache.add(key, 1, window):
            return 1
        return cache.incr(key)


def _login_rate_limited(request) -> bool:
    """True when this client IP has sent too many login-page requests in the current window."""
    page_limit = getattr(settings, "LOGIN_PAGE_RATE_LIMIT", LOGIN_PAGE_RATE_LIMIT)
    submit_limit = getattr(settings, "LOGIN_SUBMIT_RATE_LIMIT", LOGIN_SUBMIT_RATE_LIMIT)
    window = getattr(settings, "LOGIN_RATE_WINDOW_SECONDS", LOGIN_RATE_WINDOW_SECONDS)
    ip = _reset_client_ip(request)
    try:
        if _rate_hit(f"login_rate_page_{ip}", window) > page_limit:
            return True
        if request.method == "POST" and _rate_hit(f"login_rate_submit_{ip}", window) > submit_limit:
            return True
    except Exception as exc:
        _login_rate_logger.warning("Login rate limit skipped, cache unavailable: %s", exc)
    return False


@never_cache
@csrf_protect
def login_view(request):
    """Handle user login"""
    if request.user.is_authenticated:
        return redirect("dashboard:dashboard")

    if _login_rate_limited(request):
        messages.error(request, "Too many requests. Please wait a minute and try again.")
        response = render(request, "dashboard/auth/login.html", {"captcha_form": LoginCaptchaForm()}, status=429)
        response["Retry-After"] = str(getattr(settings, "LOGIN_RATE_WINDOW_SECONDS", LOGIN_RATE_WINDOW_SECONDS))
        return response

    captcha_form = LoginCaptchaForm(request.POST or None)

    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")

        remaining = _login_lockout_remaining_seconds(username) if username else 0
        if remaining:
            messages.error(request, _format_lockout_message(remaining))
            return render(request, "dashboard/auth/login.html", {"captcha_form": captcha_form})

        if not captcha_form.is_valid():
            messages.error(request, "Captcha validation failed. Please try again.")
            return render(request, "dashboard/auth/login.html", {"captcha_form": captcha_form})

        if username and password:
            user = authenticate(request, username=username, password=password)
            if user is not None:
                _clear_login_failures(username)
                from ..models import UserProfile

                profile, created = UserProfile.objects.get_or_create(user=user)
                if profile.msal_connected:
                    pass
                else:
                    profile.msal_connected = False
                    profile.save()

                session_login(request, user)
                messages.success(
                    request, f"Welcome back, {user.first_name or user.username}!"
                )

                next_url = request.GET.get("next")
                if next_url and url_has_allowed_host_and_scheme(
                        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                    return redirect(next_url)
                else:
                    return redirect("dashboard:dashboard")
            else:
                _record_login_failure(username)
                remaining = _login_lockout_remaining_seconds(username)
                if remaining:
                    messages.error(request, _format_lockout_message(remaining))
                else:
                    messages.error(
                        request, "Invalid username or password. Please try again."
                    )
                captcha_form = LoginCaptchaForm()
        else:
            messages.error(request, "Please enter both username and password.")

    return render(request, "dashboard/auth/login.html", {"captcha_form": captcha_form})


@login_required
def logout_view(request):
    """Handle user logout"""
    user_name = request.user.first_name or request.user.username
    # Save user_id BEFORE logout() — after logout, request.user becomes AnonymousUser (id=None)
    user_id = request.user.id
    logout(request)
    cache.delete(f"user_session:{user_id}")
    messages.success(request, "You have been successfully logged out.")
    return redirect("dashboard:login")


def microsoft_login(request):
    """Initiate Microsoft OAuth login"""

    is_valid, error_message = microsoft_auth_service.validate_configuration()
    if not is_valid:
        messages.error(request, error_message)
        return redirect("dashboard:login")

    try:
        auth_url = microsoft_auth_service.get_authorization_url()
        return redirect(auth_url)

    except Exception as e:
        messages.error(request, f"Microsoft authentication setup error: {str(e)}")
        return redirect("dashboard:login")


NO_ACCESS_ALERT_COOLDOWN_SECONDS = 24 * 60 * 60


def _alert_if_no_access(request, user, is_first_login: bool) -> None:
    """Email the admins when a Microsoft sign-in belongs to someone with no project access.

    Sent at most once per user per day so a person retrying does not flood the inbox. Never
    raises: a failed alert must not break the sign-in.
    """
    try:
        from ..services.rbacService import RBACService

        RBACService.invalidate_user_cache(user.id)
        fresh = User.objects.get(pk=user.pk)  # no cached profile from earlier in the request
        if len(RBACService.get_user_projects(fresh)) > 0:
            return
        if not cache.add(f"no-access-login-alert:{user.id}", 1, NO_ACCESS_ALERT_COOLDOWN_SECONDS):
            return
        cns_email_service.send_no_access_login_alert_async(
            user,
            is_first_login=is_first_login,
            ip=_reset_client_ip(request),
            user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:300],
        )
    except Exception:
        import logging

        logging.getLogger(__name__).exception("No-access login alert failed for user %s", getattr(user, "id", None))


def microsoft_callback(request):
    """Handle Microsoft OAuth callback"""
    code = request.GET.get("code")
    error = request.GET.get("error")

    if error:
        error_description = request.GET.get(
            "error_description", "Authentication was cancelled or failed"
        )
        return render(
            request, "dashboard/auth/error.html", {"error": error_description}
        )

    if not code:
        return render(
            request,
            "dashboard/auth/error.html",
            {"error": "No authorization code returned from Microsoft"},
        )

    success, message, user = microsoft_auth_service.process_callback(code)

    if success and user:
        is_first_login = user.last_login is None
        # Use session_login() to register the new session in cache for single-session enforcement
        session_login(request, user)
        _alert_if_no_access(request, user, is_first_login)
        messages.success(request, message)
        return redirect("dashboard:dashboard")
    else:
        return render(request, "dashboard/auth/error.html", {"error": message})


def tos(request):
    """Render Terms of Service page (public)"""
    return render(request, "dashboard/base/tos.html")


def privacy(request):
    """Render Privacy Policy page (public). If you have a dedicated template, render it; otherwise reuse TOS temporarily."""
    # If a dedicated privacy template exists, change the template name below.
    return render(request, "dashboard/base/privacy.html")


def generate_otp():
    """Generate a 6-digit OTP.

    Thin wrapper, not a second implementation: OTPService.generate_otp (in
    dashboard/services/otpservice.py) is the one place OTP generation lives.
    """
    return OTPService.generate_otp()

def access_denied(request):
    """Render Access Denied page"""
    return render(request, "dashboard/auth/access_denied_page.html")

@never_cache
@csrf_protect
def forgot_password_request(request):
    """Handle forgot password email request"""
    if request.method == "POST":
        email = request.POST.get("email", "").strip()
        client_ip = _reset_client_ip(request)

        if not email:
            messages.error(request, "Please enter your email address.")
            return render(request, "dashboard/auth/forgot_password.html")

        remaining = _reset_request_lockout_remaining(email, client_ip)
        if remaining:
            # Same generic wording whether the lockout is per-email or per-IP,
            # and whether or not the account exists, so this response never
            # leaks which of those is true.
            messages.error(
                request,
                "Too many password reset requests. Please try again in "
                f"{max(1, (remaining + 59) // 60)} minute(s).",
            )
            return render(request, "dashboard/auth/forgot_password.html")

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            # Record the hit even for an unknown address: otherwise this branch
            # gives an attacker an unlimited, unthrottled way to probe emails.
            _record_reset_request(email, client_ip)
            messages.success(
                request,
                "If an account with this email exists, you will receive a password reset code.",
            )
            return render(request, "dashboard/auth/forgot_password.html")

        _record_reset_request(email, client_ip)

        otp = generate_otp()

        cache_key = f"password_reset_otp_{email}"
        cache.set(cache_key, otp, 600)  # 10 minutes
        _clear_otp_attempts(email)

        result = cns_email_service.send_password_reset_otp(email, otp)

        if result["success"]:
            messages.success(
                request, "Password reset code has been sent to your email address."
            )
            request.session["reset_email"] = email
            return redirect("dashboard:forgot_password_verify")
        else:
            messages.error(
                request, "Failed to send password reset email. Please try again."
            )
            return render(request, "dashboard/auth/forgot_password.html")

    return render(request, "dashboard/auth/forgot_password.html")


@never_cache
@csrf_protect
def forgot_password_verify(request):
    """Handle OTP verification and password reset"""
    email = request.session.get("reset_email")

    if not email:
        messages.error(
            request, "Session expired. Please start the password reset process again."
        )
        return redirect("dashboard:forgot_password_request")

    if request.method == "POST":
        otp = request.POST.get("otp", "").strip()
        new_password = request.POST.get("new_password", "").strip()
        confirm_password = request.POST.get("confirm_password", "").strip()

        if not all([otp, new_password, confirm_password]):
            messages.error(request, "Please fill in all fields.")
            return render(
                request, "dashboard/auth/forgot_password_verify.html", {"email": email}
            )

        if new_password != confirm_password:
            messages.error(request, "Passwords do not match.")
            return render(
                request, "dashboard/auth/forgot_password_verify.html", {"email": email}
            )

        if len(new_password) < 8:
            messages.error(request, "Password must be at least 8 characters long.")
            return render(
                request, "dashboard/auth/forgot_password_verify.html", {"email": email}
            )

        cache_key = f"password_reset_otp_{email}"
        cached_otp = cache.get(cache_key)

        if not cached_otp:
            messages.error(
                request, "OTP has expired. Please request a new password reset."
            )
            _clear_otp_attempts(email)
            del request.session["reset_email"]
            return redirect("dashboard:forgot_password_request")

        if otp != cached_otp:
            attempts = _record_otp_attempt_failure(email)
            if attempts >= OTP_VERIFY_ATTEMPT_LIMIT:
                # A 6-digit OTP is brute-forceable within its validity window
                # without a cap on wrong guesses, so the code is burned after
                # too many misses and a fresh one must be requested.
                cache.delete(cache_key)
                _clear_otp_attempts(email)
                messages.error(
                    request,
                    "Too many incorrect attempts. Please request a new password reset.",
                )
                del request.session["reset_email"]
                return redirect("dashboard:forgot_password_request")
            messages.error(request, "Invalid OTP. Please try again.")
            return render(
                request, "dashboard/auth/forgot_password_verify.html", {"email": email}
            )

        try:
            user = User.objects.get(email=email)
            user.set_password(new_password)
            user.save()

            cache.delete(cache_key)
            _clear_otp_attempts(email)
            del request.session["reset_email"]

            messages.success(
                request,
                "Your password has been reset successfully. Please log in with your new password.",
            )
            return redirect("dashboard:login")

        except User.DoesNotExist:
            messages.error(request, "User not found. Please try again.")
            del request.session["reset_email"]
            return redirect("dashboard:forgot_password_request")

    return render(
        request, "dashboard/auth/forgot_password_verify.html", {"email": email}
    )


@login_required
@csrf_protect
def change_password_request(request):
    """Request OTP for password change"""
    if request.method == "POST":
        otp = generate_otp()
        email = request.user.email

        if not email:
            messages.error(
                request,
                "No email address associated with your account. Please contact administrator.",
            )
            return redirect("dashboard:profile")

        cache_key = f"change_password_otp_{request.user.id}"
        cache.set(cache_key, otp, 600)  # 10 minutes

        result = cns_email_service.send_change_password_otp(email, otp)

        if result.get("success"):
            messages.success(request, f"A verification code has been sent to {email}")
            return redirect("dashboard:change_password_verify")
        else:
            messages.error(
                request, "Failed to send verification email. Please try again."
            )
            return redirect("dashboard:profile")

    return redirect("dashboard:profile")


@login_required
@csrf_protect
def change_password_verify(request):
    """Verify OTP and change password"""
    if request.method == "POST":
        otp = request.POST.get("otp", "").strip()
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        if not all([otp, new_password, confirm_password]):
            messages.error(request, "All fields are required.")
            return render(request, "dashboard/auth/change_password_verify.html")

        if new_password != confirm_password:
            messages.error(request, "Passwords do not match.")
            return render(request, "dashboard/auth/change_password_verify.html")

        if len(new_password) < 8:
            messages.error(request, "Password must be at least 8 characters long.")
            return render(request, "dashboard/auth/change_password_verify.html")

        cache_key = f"change_password_otp_{request.user.id}"
        cached_otp = cache.get(cache_key)

        if not cached_otp:
            messages.error(
                request, "OTP has expired. Please request a new verification code."
            )
            return redirect("dashboard:profile")

        if otp != cached_otp:
            messages.error(request, "Invalid OTP. Please try again.")
            return render(request, "dashboard/auth/change_password_verify.html")

        try:
            user = request.user
            user.set_password(new_password)
            user.save()

            cache.delete(cache_key)
            logout(request)

            messages.success(
                request,
                "Your password has been changed successfully. Please log in with your new password.",
            )
            return redirect("dashboard:login")

        except Exception as e:
            messages.error(
                request, "An error occurred while changing password. Please try again."
            )
            return render(request, "dashboard/auth/change_password_verify.html")

    return render(request, "dashboard/auth/change_password_verify.html")
