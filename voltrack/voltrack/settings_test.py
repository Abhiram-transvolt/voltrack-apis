"""
Test-only settings override: forces SQLite + local-memory cache so the test
suite doesn't depend on reaching the shared Postgres/Redis instances.
Run with: python manage.py test --settings=voltrack.settings_test
"""
from .settings import *  # noqa: F401,F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "test_db.sqlite3",
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

# Django 5.x raises ImproperlyConfigured the moment SECRET_KEY is accessed if
# it's empty -- and `settings.SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")` is
# None whenever that env var isn't set, which is normal for a CI container
# (docker run with no .env / no Secrets Manager). That crash hits any test
# that touches a session (e.g. Client.force_login) before it even runs. This
# is a fixed, obviously-fake, test-only value -- never used to serve real
# traffic, so there's no secret to actually keep secret here.
if not SECRET_KEY:
    SECRET_KEY = "django-insecure-test-only-secret-key-never-used-in-production"

# django_recaptcha's AppConfig raises ImproperlyConfigured at django.setup()
# time (before any test even runs) unless RECAPTCHA_PRIVATE_KEY is a str.
# In CI (docker run with no .env / no Secrets Manager) CAPTCHA_SITE_KEY /
# CAPTCHA_SECRET_KEY are unset -> None -> crash. These are Google's public,
# well-known test keys (documented at
# https://developers.google.com/recaptcha/docs/faq#id-like-to-run-automated-tests-with-recaptcha-what-should-i-do)
# meant for exactly this: they always validate, no real account needed.
RECAPTCHA_PUBLIC_KEY = "6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI"
RECAPTCHA_PRIVATE_KEY = "6LeIxAcTAAAAAGG-vFI1TnRWxMZNFuojJ4WifJWe"
# django_recaptcha's own system check (correctly) flags the test keys above
# as unsafe for production -- expected and fine here since this settings
# module is test-only and never used to serve real traffic.
SILENCED_SYSTEM_CHECKS = list(globals().get("SILENCED_SYSTEM_CHECKS", [])) + [
    "django_recaptcha.recaptcha_test_key_error",
]


class _DisableMigrations(dict):
    """Build test tables straight from current model state.

    Several migrations use Postgres-only raw SQL (e.g. `DO $$ ... $$` blocks),
    which SQLite can't run. Skipping migrations for the test DB sidesteps that
    entirely -- Django creates tables from the models as they exist today.
    """

    def __contains__(self, key):
        return True

    def __getitem__(self, key):
        return None


MIGRATION_MODULES = _DisableMigrations()
