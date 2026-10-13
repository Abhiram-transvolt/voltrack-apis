"""
Runs the Django admin panel (admin_panel/) inside the FastAPI process.

Why: production is a single ECS container behind an ALB that forwards every
path to the API's port. Embedding the admin means starting the API also starts
the admin, and https://<host>/admin/ works with no extra service, target group
or listener rule.

How: a pure-ASGI middleware sits outermost on the FastAPI app. Requests under
/admin and /static are handed to Django's WSGI app untouched (path included,
so admin_panel/voltrack_admin/urls.py works as-is); everything else flows on to
FastAPI, API-key auth and rate limiting. Admin requests therefore bypass the
API's x-api-key check and are protected by Django's own login.

Safe by default: outside local development the admin only turns on when
DJANGO_SECRET_KEY and DJANGO_ADMIN_PASSWORD are set, so a deploy can never
expose /admin with Django's insecure dev key or the built-in default password.
Any failure to load Django disables the admin and never stops the API.

CLI (run once at container start, before uvicorn, see Dockerfile):
    python admin_embed.py prepare    # migrate admin's SQLite + ensure superuser
"""

import logging
import os
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger("admin_embed")

ADMIN_DIR = Path(__file__).resolve().parent / "admin_panel"
URL_PREFIXES = ("/admin", "/static")


def _is_development() -> bool:
    return os.getenv("ENVIRONMENT", "development").lower() == "development"


def admin_enabled() -> tuple:
    """(enabled, reason). Reason explains a disabled state for the logs."""
    if os.getenv("ADMIN_PANEL_ENABLED", "true").lower() != "true":
        return False, "ADMIN_PANEL_ENABLED=false"
    if not _is_development():
        missing = [k for k in ("DJANGO_SECRET_KEY", "DJANGO_ADMIN_PASSWORD") if not os.getenv(k)]
        if missing:
            return False, f"{', '.join(missing)} not set (required outside development)"
    return True, ""


def _setup_django() -> None:
    if str(ADMIN_DIR) not in sys.path:
        sys.path.insert(0, str(ADMIN_DIR))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "voltrack_admin.settings")
    # Behind the ALB the site is HTTPS: production-safe defaults. Local
    # development keeps Django's plain-HTTP-friendly defaults.
    if not _is_development():
        os.environ.setdefault("DJANGO_DEBUG", "false")
    # Several uvicorn workers (and tasks) each hold their own SQLite file, so
    # keep sessions in a signed cookie that any of them can validate.
    os.environ.setdefault("DJANGO_SESSION_ENGINE", "django.contrib.sessions.backends.signed_cookies")
    os.environ.setdefault("DJANGO_DB_PATH", "/tmp/admin_db.sqlite3" if os.name != "nt" else str(ADMIN_DIR / "db.sqlite3"))

    import django
    django.setup()


def prepare_database() -> None:
    """Create/upgrade the admin's own SQLite tables and the initial superuser."""
    enabled, reason = admin_enabled()
    if not enabled:
        logger.warning("Admin panel not prepared: %s", reason)
        return
    _setup_django()
    from django.core.management import call_command
    call_command("migrate", database="default", interactive=False, verbosity=0)
    call_command("ensure_superuser")


class _AdminASGI:
    """Pure-ASGI middleware: /admin and /static go to Django, the rest to FastAPI."""

    def __init__(self, app, wsgi_app):
        from a2wsgi import WSGIMiddleware
        self.app = app
        self.admin = WSGIMiddleware(wsgi_app)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self._is_admin_path(scope["path"]):
            await self.admin(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    @staticmethod
    def _is_admin_path(path: str) -> bool:
        return any(path == p or path.startswith(p + "/") for p in URL_PREFIXES)


def install(fastapi_app) -> Optional[str]:
    """
    Mount the Django admin on a FastAPI app. Call after every other
    add_middleware so this one ends up outermost. Returns None on success or a
    message saying why the admin is not available.
    """
    enabled, reason = admin_enabled()
    if not enabled:
        logger.warning("Admin panel disabled: %s", reason)
        return reason
    try:
        _setup_django()
        from django.core.wsgi import get_wsgi_application
        fastapi_app.add_middleware(_AdminASGI, wsgi_app=get_wsgi_application())
    except Exception as e:  # never let the admin take the API down
        logger.error("Admin panel failed to load, API continues without it: %s", e, exc_info=True)
        return str(e)
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(name)s - %(message)s")
    if sys.argv[1:] == ["prepare"]:
        try:
            prepare_database()
        except Exception as e:  # a bad admin setup must not block the API container
            logger.error("Admin panel preparation failed: %s", e, exc_info=True)
    else:
        print("usage: python admin_embed.py prepare")
