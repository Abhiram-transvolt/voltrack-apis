import uuid
from django.db import models
from django.conf import settings


class BatteryInterventionLog(models.Model):

    ALARM_TYPE_CHOICES = [
        ('temperature', 'Temperature'),
        ('battery', 'Battery'),
        ('motor', 'Motor'),
        ('brake', 'Brake'),
        ('gps', 'GPS'),
        ('connectivity', 'Connectivity'),
        ('over_speed', 'Over Speed'),
        ('charging', 'Charging Issue'),
        ('other', 'Other'),
    ]

    # --- Core Fields ---
    issue_id = models.CharField(
        max_length=6,
        unique=True,
        editable=False
    )

    issue_reported_date = models.DateField()
    issue_resolved_date = models.DateField(null=True, blank=True)

    vehicle_number = models.CharField(max_length=20)

    alarm_type = models.CharField(
        max_length=50,
        choices=ALARM_TYPE_CHOICES,
        default='other'
    )

    issue = models.TextField(blank=True)

    severity = models.CharField(
        max_length=10,
        choices=[
            ('low', 'Low'),
            ('medium', 'Medium'),
            ('high', 'High'),
            ('critical', 'Critical'),
        ]
    )

    cause = models.TextField(blank=True)
    solution = models.TextField(blank=True)

    observation = models.TextField(null=True, blank=True)
    preventive_measures = models.TextField(null=True, blank=True)

    depot = models.CharField(max_length=100)
    vehicle_model = models.CharField(max_length=100, null=True, blank=True)

    status = models.CharField(
        max_length=20,
        choices=[
            ('open', 'Open'),
            ('in_progress', 'In Progress'),
            ('resolved', 'Resolved'),
            ('closed', 'Closed'),
        ],
        default='open'
    )

    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reported_interventions',
    )
    resolved_by = models.CharField(max_length=100, null=True, blank=True)

    downtime_hours = models.FloatField(null=True, blank=True)
    remarks = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Battery Intervention Log'
        verbose_name_plural = 'Battery Intervention Logs'
        ordering = ['-issue_reported_date']
        indexes = [
            models.Index(fields=['vehicle_number']),
            models.Index(fields=['severity']),
            models.Index(fields=['depot']),
            models.Index(fields=['alarm_type']),
        ]

    def __str__(self):
        return f"{self.issue_id} - {self.vehicle_number} - {self.alarm_type}"

    def save(self, *args, **kwargs):
        if not self.issue_id:
            self.issue_id = str(uuid.uuid4()).replace('-', '')[:6].upper()
        super().save(*args, **kwargs)