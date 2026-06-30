from django.apps import AppConfig
from django.conf import settings

class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"

    def ready(self):
        print("Dashboard app ready")

        # Register RBAC cache-invalidation signals
        import dashboard.signals  # noqa: F401 — side-effect import connects @receiver handlers
        from django.db.models.signals import m2m_changed
        from dashboard.models import GroupAccess
        from dashboard.signals import on_group_access_m2m_changed
        m2m_changed.connect(on_group_access_m2m_changed, sender=GroupAccess.projects.through)
        m2m_changed.connect(on_group_access_m2m_changed, sender=GroupAccess.pages.through)

        # # Prevent duplicate scheduler in Django dev server
        # if settings.PROJECT_ENV != "prod":
        #     return

        from .scheduler import start
        start()