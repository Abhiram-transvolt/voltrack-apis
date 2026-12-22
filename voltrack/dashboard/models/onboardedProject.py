from django.conf import settings
from django.db import models


class OnboardedProject(models.Model):
    """A project added from the Onboard Project screen (built-in ones live in spv_registry.py)."""

    key = models.CharField(max_length=50, unique=True)   # e.g. ACME_CEMENT; sent to the APIs as spv
    config = models.JSONField(default=dict)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return self.key
