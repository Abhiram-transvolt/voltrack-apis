from django.db import models
from django.conf import settings
from .batteryInterventionLogs import BatteryInterventionLog

class CAPAAction(models.Model):

    ACTION_TYPE_CHOICES = [
        ('corrective', 'Corrective'),
        ('preventive', 'Preventive'),
    ]

    STATUS_CHOICES = [
        ('open', 'Open'),
        ('in_progress', 'In Progress'),
        ('verified', 'Verified'),
        ('closed', 'Closed'),
        ('overdue', 'Overdue'),
    ]

    intervention = models.ForeignKey(
        BatteryInterventionLog,
        on_delete=models.CASCADE,
        related_name='capa_actions'
    )

    action_type = models.CharField(
        max_length=20,
        choices=ACTION_TYPE_CHOICES
    )

    action_description = models.TextField()

    owner = models.CharField(
        max_length=120
    )

    due_date = models.DateField()

    completion_date = models.DateField(
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='open'
    )

    verification_30_day = models.CharField(
        max_length=30,
        choices=BatteryInterventionLog.EFFECTIVENESS_CHOICES,
        default='pending'
    )

    verification_60_day = models.CharField(
        max_length=30,
        choices=BatteryInterventionLog.EFFECTIVENESS_CHOICES,
        default='pending'
    )

    verification_90_day = models.CharField(
        max_length=30,
        choices=BatteryInterventionLog.EFFECTIVENESS_CHOICES,
        default='pending'
    )

    verification_notes = models.TextField(
        blank=True
    )

    requires_change_control = models.BooleanField(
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