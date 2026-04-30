from django.apps import AppConfig
from django.conf import settings

class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"

    def ready(self):
        print("🚀 Dashboard app ready called")

        # # Prevent duplicate scheduler in Django dev server
        # if settings.PROJECT_ENV != "prod":
        #     return

        from .scheduler import start
        start()