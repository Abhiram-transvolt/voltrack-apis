from django.conf import settings
from django.db import models


class EmailUseCase(models.Model):
    """A kind of email the system sends (e.g. battery intervention created).

    Adding a new notification = adding a row here (and a constant for its code
    in email_service.constants); recipient lists are then configured per
    project from the admin page.
    """

    code = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=150)
    module = models.CharField(max_length=100, db_index=True)
    description = models.TextField(blank=True, default="")
    is_project_scoped = models.BooleanField(
        default=True,
        help_text="Tick for emails that differ per project (and depot). Untick for general "
        "emails such as feedback or security alerts, which use one list for the whole system.",
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["module", "sort_order", "name"]
        verbose_name = "Email use case"
        verbose_name_plural = "Email use cases"

    def __str__(self):
        return self.name


class EmailRecipientRule(models.Model):
    """To / CC / BCC lists for one use case in one project (optionally one depot).

    ``depot`` is free text; blank means "all depots of the project". Blank is
    stored as '' (not NULL) so the unique constraint below also covers the
    project-wide row.
    """

    # NULL project = a general (system-wide) list, for use cases that are not project-scoped.
    project = models.ForeignKey(
        "dashboard.Project", on_delete=models.PROTECT, related_name="email_rules",
        null=True, blank=True,
    )
    depot = models.CharField(max_length=100, blank=True, default="")
    use_case = models.ForeignKey(
        EmailUseCase, on_delete=models.PROTECT, related_name="rules"
    )
    to_list = models.JSONField(default=list, blank=True)
    cc_list = models.JSONField(default=list, blank=True)
    bcc_list = models.JSONField(default=list, blank=True)
    merge_with_project = models.BooleanField(
        default=False,
        help_text="Depot rows only: add these addresses on top of the project-wide list "
        "instead of replacing it.",
    )
    is_enabled = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["project__name", "depot", "use_case__sort_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "depot", "use_case"],
                condition=models.Q(project__isnull=False),
                name="uniq_email_rule_project_depot_usecase",
            ),
            models.UniqueConstraint(
                fields=["use_case"],
                condition=models.Q(project__isnull=True),
                name="uniq_email_rule_general_usecase",
            ),
        ]
        verbose_name = "Email recipient rule"
        verbose_name_plural = "Email recipient rules"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.use_case_id:
            if self.project_id is None and self.use_case.is_project_scoped:
                raise ValidationError({"project": "This email type is per project - choose a project."})
            if self.project_id is not None and not self.use_case.is_project_scoped:
                raise ValidationError({"project": "This is a general email type - leave the project empty."})
        if self.project_id is None and (self.depot or "").strip():
            raise ValidationError({"depot": "General lists cannot have a depot."})

    def save(self, *args, **kwargs):
        self.depot = (self.depot or "").strip()
        super().save(*args, **kwargs)

    def __str__(self):
        if self.project_id is None:
            scope = "General"
        else:
            scope = f"{self.project} / {self.depot}" if self.depot else str(self.project)
        return f"{self.use_case.code} - {scope}"

    def snapshot(self):
        """Plain-dict copy of the editable fields (used for the audit trail)."""
        return {
            "to": list(self.to_list or []),
            "cc": list(self.cc_list or []),
            "bcc": list(self.bcc_list or []),
            "merge_with_project": self.merge_with_project,
            "is_enabled": self.is_enabled,
        }


class EmailRecipientRuleHistory(models.Model):
    """Audit trail: who changed which list, when, and what it was before."""

    ACTION_CREATED = "created"
    ACTION_UPDATED = "updated"
    ACTION_DELETED = "deleted"
    ACTION_CHOICES = [
        (ACTION_CREATED, "Created"),
        (ACTION_UPDATED, "Updated"),
        (ACTION_DELETED, "Deleted"),
    ]

    # Snapshot columns so history survives deleting the rule itself.
    rule = models.ForeignKey(
        EmailRecipientRule,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="history",
    )
    project_name = models.CharField(max_length=100)
    depot = models.CharField(max_length=100, blank=True, default="")
    use_case_code = models.CharField(max_length=100)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    old_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    changed_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-changed_at", "-id"]
        verbose_name = "Email recipient rule history"
        verbose_name_plural = "Email recipient rule history"

    def __str__(self):
        return f"{self.action} {self.use_case_code} ({self.project_name}) at {self.changed_at:%Y-%m-%d %H:%M}"
