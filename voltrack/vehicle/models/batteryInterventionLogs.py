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

    SEVERITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]

    STATUS_CHOICES = [
        ('open', 'Open'),
        ('in_progress', 'In Progress'),
        ('under_review', 'Under Review'),
        ('resolved', 'Resolved'),
        ('closed', 'Closed'),
    ]

    RCA_CATEGORY_CHOICES = [
        ('equipment_failure', 'Equipment Failure'),
        ('human_error', 'Human Error'),
        ('process_gap', 'Process Gap'),
        ('external_factor', 'External Factor'),
    ]

    EFFECTIVENESS_CHOICES = [
        ('pending', 'Pending'),
        ('effective', 'Effective'),
        ('ineffective', 'Ineffective'),
    ]

    # =========================================================
    # CORE FIELDS
    # =========================================================

    issue_id = models.CharField(
        max_length=6,
        unique=True,
        editable=False
    )

    issue_reported_date = models.DateField()

    issue_resolved_date = models.DateField(
        null=True,
        blank=True
    )

    vehicle_number = models.CharField(
        max_length=20
    )

    alarm_type = models.CharField(
        max_length=50,
        choices=ALARM_TYPE_CHOICES,
        default='other'
    )

    severity = models.CharField(
        max_length=10,
        choices=SEVERITY_CHOICES
    )

    depot = models.CharField(
        max_length=100
    )

    project_depot = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    vehicle_model = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='open'
    )

    # =========================================================
    # ISO CAPA / RCA FIELDS
    # =========================================================

    issue = models.TextField(blank=True)

    cause = models.TextField(blank=True)

    rca_category = models.CharField(
        max_length=50,
        choices=RCA_CATEGORY_CHOICES,
        null=True,
        blank=True
    )

    solution = models.TextField(blank=True)

    preventive_measures = models.TextField(
        null=True,
        blank=True
    )

    observation = models.TextField(
        null=True,
        blank=True
    )

    effectiveness_check = models.CharField(
        max_length=20,
        choices=EFFECTIVENESS_CHOICES,
        default='pending'
    )

    effectiveness_review_date = models.DateField(
        null=True,
        blank=True
    )

    # =========================================================
    # RESPONSIBILITY / ACCOUNTABILITY
    # =========================================================

    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reported_interventions',
        editable=False
    )

    last_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_interventions',
        editable=False
    )

    resolved_by = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='closed_interventions'
    )

    # =========================================================
    # OPERATIONAL DATA
    # =========================================================

    downtime_hours = models.FloatField(
        null=True,
        blank=True
    )

    remarks = models.TextField(
        null=True,
        blank=True
    )

    # =========================================================
    # AUDIT TRAIL
    # =========================================================

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        verbose_name = 'Battery Intervention Log'
        verbose_name_plural = 'Battery Intervention Logs'
        ordering = ['-issue_reported_date']

        indexes = [
            models.Index(fields=['vehicle_number']),
            models.Index(fields=['severity']),
            models.Index(fields=['depot']),
            models.Index(fields=['alarm_type']),
            models.Index(fields=['status']),
            models.Index(fields=['issue_reported_date']),
        ]

    def __str__(self):
        return f"{self.issue_id} - {self.vehicle_number}"

    def save(self, *args, **kwargs):

        user = kwargs.pop('user', None)

        if not self.issue_id:
            self.issue_id = (
                str(uuid.uuid4())
                .replace('-', '')[:6]
                .upper()
            )

        if user:

            if not self.pk:
                self.reported_by = user

            self.last_updated_by = user

            if self.status == 'closed':
                self.closed_by = user

        super().save(*args, **kwargs)


# =========================================================
# MULTIPLE ATTACHMENTS MODEL
# =========================================================

def _attachment_upload_path(instance, filename):
    """
    Files are stored at:
      MEDIA_ROOT/battery_intervention_attachments/<issue_id>/<filename>

    - The FK 'intervention' links via the integer PK (Django standard).
    - The issue_id (e.g. 'A3F9C1') is used only for the folder name so
      files are easy to locate on disk per-issue.
    """
    issue_id = instance.intervention.issue_id if instance.intervention_id else 'unknown'
    return f'battery_intervention_attachments/{issue_id}/{filename}'


class BatteryInterventionAttachment(models.Model):

    intervention = models.ForeignKey(
        BatteryInterventionLog,
        on_delete=models.CASCADE,
        related_name='attachments'
    )

    file = models.FileField(
        upload_to=_attachment_upload_path,   # per-issue subfolder
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    uploaded_at = models.DateTimeField(
        auto_now_add=True
    )

    description = models.CharField(
        max_length=255,
        null=True,
        blank=True
    )

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.intervention.issue_id} - Attachment"