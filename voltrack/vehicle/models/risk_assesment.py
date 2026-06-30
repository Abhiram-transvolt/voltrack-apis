from django.db import models
from django.conf import settings
from .batteryInterventionLogs import BatteryInterventionLog

class RiskAssessment(models.Model):

    intervention = models.OneToOneField(
        BatteryInterventionLog,
        on_delete=models.CASCADE,
        related_name='risk_assessment'
    )

    hazard_type = models.CharField(
        max_length=100
    )

    hazard_scope = models.CharField(
        max_length=100,
        blank=True
    )

    likelihood = models.PositiveIntegerField()

    severity = models.PositiveIntegerField()

    detectability = models.PositiveIntegerField(
        default=1
    )

    rpn_score = models.PositiveIntegerField(
        default=0
    )

    current_controls = models.TextField(
        blank=True
    )

    detection_gap = models.TextField(
        blank=True
    )

    regulatory_notification_required = models.BooleanField(
        default=False
    )

    insurance_notification_required = models.BooleanField(
        default=False
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    def save(self, *args, **kwargs):
        l = self.likelihood or 0
        s = self.severity or 0
        d = self.detectability or 0
        self.rpn_score = l * s * d
        super().save(*args, **kwargs)