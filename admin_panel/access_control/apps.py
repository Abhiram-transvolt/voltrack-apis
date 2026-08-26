from django.apps import AppConfig


class AccessControlConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "access_control"
    verbose_name = "API Access Control"

    def ready(self):
        import access_control.signals  # noqa: F401  registers the cache-invalidation signals
