from django.db import models
from django.conf import settings
from .batteryInterventionLogs import BatteryInterventionLog


class LessonsLearned(models.Model):

    intervention = models.OneToOneField(
        BatteryInterventionLog,
        on_delete=models.CASCADE,
        related_name='lessons_learned'
    )

    summary = models.TextField()

    what_worked_well = models.TextField(
        blank=True
    )

    what_failed = models.TextField(
        blank=True
    )

    key_insight = models.TextField(
        blank=True
    )

    recommendations = models.TextField(
        blank=True
    )

    failure_mode_tag = models.CharField(
        max_length=120,
        blank=True
    )

    resolution_approach_tag = models.CharField(
        max_length=120,
        blank=True
    )

    time_to_detect_hours = models.FloatField(
        null=True,
        blank=True
    )

    time_to_resolve_hours = models.FloatField(
        null=True,
        blank=True
    )

    recurrence_count = models.PositiveIntegerField(
        default=0
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )