import logging
import re
from datetime import timedelta
from django.db import models, transaction
from django.conf import settings
from django.utils import timezone

from dashboard.spv_registry import project_code_for
from email_service.services.emailservice import cns_email_service

logger = logging.getLogger(__name__)

# New issue ids look like BIL-NGP-9710-02678: record type, project code, last 4 characters of the
# vehicle number, then a number from one global counter that only ever goes up.
ISSUE_ID_PREFIX = 'BIL'
FIRST_ISSUE_NUMBER = 2678


def vehicle_suffix(vehicle_number):
    """Last 4 letters/digits of a vehicle number ('MH 04 LY 9710' -> '9710'), left-padded with 0."""
    cleaned = re.sub(r'[^A-Za-z0-9]', '', vehicle_number or '').upper()
    return cleaned[-4:].rjust(4, '0')


def format_issue_id(project, vehicle_number, number):
    return f"{ISSUE_ID_PREFIX}-{project_code_for(project)}-{vehicle_suffix(vehicle_number)}-{number:05d}"


class InterventionIdCounter(models.Model):
    """One row holding the last issue number handed out. The number only ever increases and is
    never reused, even if a log is deleted."""

    last_value = models.PositiveBigIntegerField(default=FIRST_ISSUE_NUMBER - 1)

    class Meta:
        verbose_name = 'Intervention id counter'
        verbose_name_plural = 'Intervention id counter'

    def __str__(self):
        return f"Last issue number: {self.last_value}"

    @classmethod
    def next_number(cls):
        """Reserve the next number. Must run inside a transaction: the row is locked until it ends,
        so two logs saved at the same moment can never get the same number."""
        counter, _ = cls.objects.select_for_update().get_or_create(pk=1)
        counter.last_value += 1
        counter.save(update_fields=['last_value'])
        return counter.last_value


class BatteryInterventionLog(models.Model):


    SEVERITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]

    # Set by the daily auto-scan from its readings (see generate_auto_battery_interventions);
    # manual tickets leave it blank.
    PRIORITY_CHOICES = [
        ('p1', 'P1 · High'),
        ('p2', 'P2 · Medium'),
        ('p3', 'P3 · Low'),
    ]

    STATUS_CHOICES = [
        ('open', 'Open'),
        ('acknowledged', 'Acknowledged'),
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

    # Statuses that mean the problem has been dealt with.
    RESOLUTION_STATUSES = ('resolved', 'closed')

    # What must be on record before an issue can be marked Resolved or Closed.
    RESOLUTION_REQUIRED_FIELDS = (
        ('solution', 'Solution'),
        ('resolved_by', 'Resolved By'),
        ('downtime_hours', 'Downtime (hrs)'),
    )

    # Default severity for each alarm type offered on the form (the user can still change it).
    ALARM_DEFAULT_SEVERITY = {
        'thermal_runaway': 'critical',
        'bms_fault': 'high',
        'cell_imbalance': 'medium',
        'overcharge': 'high',
        'over_discharge': 'high',
        'capacity_degradation': 'medium',
        'leakage': 'critical',
        'physical_damage': 'high',
        'temperature_overheating': 'high',
        'insulation_failure': 'critical',
        'voltage_imbalance': 'high',
        'soc_imbalance': 'high',
        'soc_jump_drop': 'high',
        'other': 'medium',
    }

    # Days allowed to close an issue, counted from the reported date, by severity.
    TARGET_CLOSURE_DAYS = {
        'critical': 2,
        'high': 3,
        'medium': 7,
        'low': 10,
    }

    # Review dates are counted from the resolved date: the effectiveness review,
    # then the 30-day and 60-day follow-ups.
    REVIEW_OFFSET_DAYS = {
        'effectiveness_review_date': 7,
        'review_date_30': 30,
        'review_date_60': 60,
    }

    SOURCE_CHOICES = [
        ('manual', 'Manual'),
        ('auto', 'Auto-generated'),
    ]

    # =========================================================
    # CORE FIELDS
    # =========================================================

    issue_id = models.CharField(
        max_length=24,
        unique=True,
        editable=False,
        help_text='e.g. BIL-NGP-9710-02678. Older logs keep their original 6-character ids.',
    )

    issue_reported_date = models.DateField()

    issue_resolved_date = models.DateField(
        null=True,
        blank=True
    )

    resolved_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        help_text='Set automatically the moment status transitions to Resolved. '
                  'Used as the anchor for the auto-close-after-N-days rule.',
    )

    vehicle_number = models.CharField(
        max_length=20
    )

    alarm_type = models.CharField(
        max_length=100,
        blank=True
    )

    # A ticket is either a fault (it has an alarm type) or planned Preventive Maintenance (no alarm;
    # it is filed under a category instead).
    TICKET_FAULT = 'fault'
    TICKET_PM = 'preventive_maintenance'
    TICKET_TYPE_CHOICES = [(TICKET_FAULT, 'Fault'), (TICKET_PM, 'Preventive Maintenance')]
    PM_CATEGORY_CHOICES = [('bcs', 'BCS'), ('hv_lv', 'HV / LV')]

    ticket_type = models.CharField(
        max_length=30,
        choices=TICKET_TYPE_CHOICES,
        default=TICKET_FAULT,
    )

    pm_category = models.CharField(
        max_length=10,
        choices=PM_CATEGORY_CHOICES,
        blank=True,
        default='',
        help_text='Category of a Preventive Maintenance ticket. Blank on fault tickets.',
    )

    severity = models.CharField(
        max_length=10,
        choices=SEVERITY_CHOICES
    )

    priority = models.CharField(
        max_length=2,
        choices=PRIORITY_CHOICES,
        null=True,
        blank=True,
        help_text='Set by the daily auto-scan from its readings; blank on manual tickets.',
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

    battery_pack_id_serial_number = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    asset_tag = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    affected_quantity = models.PositiveIntegerField(
        null=True,
        blank=True
    )

    fault_code = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    target_closure_date = models.DateField(
        null=True,
        blank=True
    )

    owner = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    reinspection_date = models.DateField(
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='open'
    )

    # Set when the field team acknowledges the ticket (status Open -> Acknowledged).
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='acknowledged_interventions',
        editable=False,
    )

    acknowledged_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        help_text='The moment the ticket was acknowledged.',
    )

    acknowledgement_note = models.CharField(
        max_length=500,
        blank=True,
        help_text='Optional note left when acknowledging (for example an expected visit time).',
    )

    # =========================================================
    # ORIGIN / TRACEABILITY (how the log came to exist)
    # =========================================================

    source = models.CharField(
        max_length=10,
        choices=SOURCE_CHOICES,
        default='manual',
        db_index=True,
        help_text='Whether a person logged this or the daily auto-scan raised it.',
    )

    recurrence_of = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='recurrences',
        help_text='Earlier resolved/closed log for the same vehicle and problem that this one repeats.',
    )

    detection_window_start = models.DateField(
        null=True,
        blank=True,
        help_text='First day of the data window an auto-generated log was detected from.',
    )

    detection_window_end = models.DateField(
        null=True,
        blank=True,
        help_text='Last day of the data window an auto-generated log was detected from.',
    )

    evidence = models.JSONField(
        default=dict,
        blank=True,
        help_text='Readings, the thresholds in force and the reason for the severity (auto-generated logs).',
    )

    # ====================================   =====================
    # ISO CAPA / RCA FIELDS
    # =========================================================

    issue = models.TextField(blank=True)

    cause = models.TextField(blank=True)

    rca_methodology = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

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

    review_date_30 = models.DateField(
        null=True,
        blank=True,
        verbose_name='30-day review date',
        help_text='Filled automatically as resolved date + 30 days.',
    )

    review_date_60 = models.DateField(
        null=True,
        blank=True,
        verbose_name='60-day review date',
        help_text='Filled automatically as resolved date + 60 days.',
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

    # Which team did the resolving. External is only valid while an external team is involved.
    RESOLVER_FIELD_TEAM = 'field_team'
    RESOLVER_EXTERNAL_TEAM = 'external_team'
    RESOLVER_TYPE_CHOICES = [
        (RESOLVER_FIELD_TEAM, 'Field Team'),
        (RESOLVER_EXTERNAL_TEAM, 'External Team'),
    ]

    resolver_type = models.CharField(
        max_length=20,
        choices=RESOLVER_TYPE_CHOICES,
        blank=True,
        default='',
        help_text='Field Team or External Team. Blank on tickets resolved before this was recorded.',
    )

    external_team_involved = models.BooleanField(
        default=False,
        help_text='Turn on when an outside team (vendor, OEM, contractor) works on this ticket.',
    )

    external_team_name = models.CharField(
        max_length=150,
        blank=True,
        default='',
        help_text='Name of the external team or company.',
    )

    team = models.CharField(
        max_length=50,
        default='BFI',
        help_text='Team responsible for the intervention (BFI, ITMS etc)'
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

    def missing_resolution_details(self):
        """Labels of the resolution details still blank (empty list = ready to resolve)."""
        missing = []
        for field, label in self.RESOLUTION_REQUIRED_FIELDS:
            value = getattr(self, field)
            if value is None or (isinstance(value, str) and not value.strip()):
                missing.append(label)
        return missing

    @property
    def is_preventive_maintenance(self):
        return self.ticket_type == self.TICKET_PM

    @property
    def alarm_display(self):
        """What the 'Alarm Type' column shows: the alarm's name, or 'Preventive Maintenance - BCS' for a PM ticket."""
        if self.is_preventive_maintenance:
            category = self.get_pm_category_display() if self.pm_category else ''
            return f'Preventive Maintenance - {category}' if category else 'Preventive Maintenance'
        from vehicle.alarm_types import alarm_label
        return alarm_label(self.alarm_type)

    @property
    def is_overdue(self):
        """Past the target closure date and not yet resolved or closed."""
        return bool(
            self.target_closure_date
            and self.status not in self.RESOLUTION_STATUSES
            and self.target_closure_date < timezone.localdate()
        )

    @property
    def days_overdue(self):
        return (timezone.localdate() - self.target_closure_date).days if self.is_overdue else 0

    @classmethod
    def default_target_closure_date(cls, reported_date, severity):
        days = cls.TARGET_CLOSURE_DAYS.get(severity)
        if not reported_date or days is None:
            return None
        return reported_date + timedelta(days=days)

    def apply_target_closure_default(self, previous=None):
        """Set the target closure date from severity when blank, and keep an auto-set date in
        step when severity or the reported date change. A date someone chose is never touched."""
        new_default = self.default_target_closure_date(self.issue_reported_date, self.severity)
        if new_default is None:
            return
        if not self.target_closure_date:
            self.target_closure_date = new_default
        elif previous:
            old_default = self.default_target_closure_date(
                previous.get('issue_reported_date'), previous.get('severity'))
            if self.target_closure_date == old_default:
                self.target_closure_date = new_default

    @property
    def issue_summary(self):
        """First line of the issue. Automatic tickets put a one-line headline there and the
        day-by-day readings below it; use this wherever a short summary is wanted."""
        return (self.issue or '').strip().split('\n', 1)[0]

    def apply_resolution_defaults(self):
        """Fill the resolved date and the 7 / 30 / 60-day review dates when blank."""
        if not self.issue_resolved_date:
            self.issue_resolved_date = timezone.localdate()
        for field, days in self.REVIEW_OFFSET_DAYS.items():
            if not getattr(self, field):
                setattr(self, field, self.issue_resolved_date + timedelta(days=days))

    def save(self, *args, **kwargs):
        # Take the next issue number and save the log in one transaction: if the save fails the
        # number goes back, and the counter row stays locked until the log exists.
        with transaction.atomic():
            if not self.issue_id:
                self.issue_id = format_issue_id(
                    self.depot or self.project_depot, self.vehicle_number, InterventionIdCounter.next_number())
            self._save_log(*args, **kwargs)

    def _save_log(self, *args, **kwargs):

        user = kwargs.pop('user', None)

        status_before_save = None
        previous = None
        if self.pk:
            previous = BatteryInterventionLog.objects.filter(pk=self.pk).values(
                'status', 'severity', 'issue_reported_date').first()
            status_before_save = previous['status'] if previous else None

        self.apply_target_closure_default(previous)
        # Preventive Maintenance has no alarm, and a fault has no PM category.
        if self.ticket_type == self.TICKET_PM:
            self.alarm_type = ''
        else:
            self.pm_category = ''

        if user:

            if not self.pk:
                self.reported_by = user

            self.last_updated_by = user

            if self.status == 'closed':
                self.closed_by = user

        is_closing = self.pk and self.status == 'closed' and status_before_save != 'closed'

        # Moving into Resolved/Closed: stamp the resolved date and schedule the
        # 7 / 30 / 60-day reviews (only fields still blank, never overwriting input).
        if (
            self.status in self.RESOLUTION_STATUSES
            and status_before_save not in self.RESOLUTION_STATUSES
        ):
            self.apply_resolution_defaults()

        # Acknowledged by the field team: record who and when (whichever screen set the status).
        if self.status == 'acknowledged' and not self.acknowledged_at:
            self.acknowledged_at = timezone.now()
            if user and not self.acknowledged_by_id:
                self.acknowledged_by = user

        # Stamp the moment this log entered Resolved — the auto-close rule
        # (see InterventionAutoCloseRule) counts its configured day window
        # from here, not from issue_resolved_date (a manually-entered field
        # that doesn't reliably track the actual status transition).
        if self.status == 'resolved' and status_before_save != 'resolved':
            self.resolved_at = timezone.now()

        super().save(*args, **kwargs)

        # Keep a trail of who moved the issue to which status, and when.
        if previous is None or previous['status'] != self.status:
            InterventionStatusChange.objects.create(
                log=self,
                from_status=(previous or {}).get('status', ''),
                to_status=self.status,
                changed_by=user,
            )

        if is_closing:
            try:
                cns_email_service.send_battery_intervention_closed_alert_async(self, closed_by=user)
            except Exception as exc:
                logger.exception(
                    "Failed to queue battery intervention closed email for %s: %s",
                    self.issue_id,
                    exc,
                )


# =========================================================
# STATUS HISTORY
# =========================================================

class InterventionStatusChange(models.Model):
    """One row each time a log's status changes (and one for its first status)."""

    log = models.ForeignKey(
        BatteryInterventionLog,
        on_delete=models.CASCADE,
        related_name='status_history',
    )
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
    )
    changed_at = models.DateTimeField(default=timezone.now)
    # Free-text entry for events that are not a status move, e.g. the daily scan
    # recording a new occurrence on a ticket that is still open.
    note = models.CharField(max_length=255, blank=True, default="", db_default="")

    class Meta:
        ordering = ['-changed_at', '-id']
        verbose_name = 'Status change'
        verbose_name_plural = 'Status history'

    def __str__(self):
        if self.note:
            return f"{self.log.issue_id}: {self.note}"
        return f"{self.log.issue_id}: {self.from_status or 'new'} -> {self.to_status}"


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


class InterventionWorkLog(models.Model):
    """One entry of man-hours spent on a ticket, by the field team or the external team.

    Each visit or work session is its own row, so hours are never lumped together and can be
    totalled per team. External rows are only allowed while the ticket has an external team.
    """

    TEAM_FIELD = 'field_team'
    TEAM_EXTERNAL = 'external_team'
    TEAM_CHOICES = [(TEAM_FIELD, 'Field Team'), (TEAM_EXTERNAL, 'External Team')]
    MAX_HOURS = 500

    log = models.ForeignKey(BatteryInterventionLog, on_delete=models.CASCADE, related_name='work_logs')
    team = models.CharField(max_length=20, choices=TEAM_CHOICES)
    hours = models.DecimalField(max_digits=6, decimal_places=2, help_text='Man-hours spent in this session.')
    work_date = models.DateField(help_text='The day the work was done.')
    person = models.CharField(max_length=150, blank=True, default='', help_text='Who did the work (technician or vendor).')
    note = models.CharField(max_length=300, blank=True, default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['work_date', 'id']
        indexes = [models.Index(fields=['log', 'team'])]

    def __str__(self):
        return f'{self.log_id} {self.get_team_display()} {self.hours}h on {self.work_date}'


def work_hours_totals(log):
    """``{'field_team': Decimal, 'external_team': Decimal, 'total': Decimal}`` for one ticket."""
    from decimal import Decimal
    totals = {InterventionWorkLog.TEAM_FIELD: Decimal('0'), InterventionWorkLog.TEAM_EXTERNAL: Decimal('0')}
    for row in log.work_logs.all():
        totals[row.team] = totals.get(row.team, Decimal('0')) + row.hours
    totals['total'] = sum(totals.values(), Decimal('0'))
    return totals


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


# =========================================================
# AUTO-DETECTION RULE (singleton config)
# =========================================================

class InterventionDetectionRule(models.Model):
    """
    Singleton config for the daily auto-scan (generate_auto_battery_interventions):
    how many days a condition must hold, and the limits that count as a breach.
    Editable in the admin so a threshold change does not need a deploy. The values in
    force are copied onto each auto-generated log's ``evidence``.
    """

    window_days = models.PositiveIntegerField(
        default=3,
        help_text='Number of calendar days (ending yesterday) a condition is checked over.',
    )
    jump_drop_threshold = models.PositiveIntegerField(
        default=5,
        help_text='SOC jump/drop events in the window must be MORE than this to raise a log.',
    )
    voltage_diff_threshold = models.FloatField(
        default=0.05,
        help_text='Pack voltage difference (V) above which a day counts as imbalanced.',
    )
    top_n_per_alarm = models.PositiveIntegerField(
        default=10,
        help_text='Max new logs per alarm type, per project/vendor, per run (worst readings first).',
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='+',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Intervention Auto-Detection Rule'
        verbose_name_plural = 'Intervention Auto-Detection Rule'

    def __str__(self):
        return (
            f"{self.window_days}-day window, >{self.jump_drop_threshold} jump/drops, "
            f">{self.voltage_diff_threshold}V, top {self.top_n_per_alarm}"
        )

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1  # enforce singleton
        super().save(*args, **kwargs)


# =========================================================
# AUTO-CLOSE RULE (singleton config)
# =========================================================

class InterventionAutoCloseRule(models.Model):
    """
    Singleton config: when enabled, a BatteryInterventionLog left in
    'Resolved' for more than `days` days (counted from `resolved_at`) is
    automatically moved to 'Closed' by the close_stale_resolved_interventions
    management command, unless someone manually changes its status first.
    """

    enabled = models.BooleanField(
        default=True,
        help_text='Turn the auto-close rule on/off.'
    )

    days = models.PositiveIntegerField(
        default=5,
        help_text='Number of days a log may stay Resolved before it is auto-closed.'
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Intervention Auto-Close Rule'
        verbose_name_plural = 'Intervention Auto-Close Rule'

    def __str__(self):
        state = 'enabled' if self.enabled else 'disabled'
        return f"Auto-close Resolved → Closed after {self.days} day(s) ({state})"

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def save(self, *args, **kwargs):
        self.pk = 1  # enforce singleton
        super().save(*args, **kwargs)