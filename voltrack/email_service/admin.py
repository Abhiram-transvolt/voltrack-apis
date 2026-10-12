from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from email_service.models import (
    EmailRecipientRule,
    EmailRecipientRuleHistory,
    EmailUseCase,
)


def _clean_email_list(value, label):
    """Accept a JSON list of addresses; return it lower-cased and de-duplicated."""
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise ValidationError(f'{label} must be a JSON list, e.g. ["a@x.com", "b@x.com"].')
    cleaned, seen = [], set()
    for item in value:
        email = str(item).strip().lower()
        try:
            validate_email(email)
        except ValidationError:
            raise ValidationError(f"{label}: '{item}' is not a valid email address.")
        if email not in seen:
            seen.add(email)
            cleaned.append(email)
    return cleaned


class EmailRecipientRuleForm(forms.ModelForm):
    class Meta:
        model = EmailRecipientRule
        fields = "__all__"

    def clean_to_list(self):
        return _clean_email_list(self.cleaned_data.get("to_list"), "To")

    def clean_cc_list(self):
        return _clean_email_list(self.cleaned_data.get("cc_list"), "CC")

    def clean_bcc_list(self):
        return _clean_email_list(self.cleaned_data.get("bcc_list"), "BCC")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_enabled") and not cleaned.get("to_list") and "to_list" not in self.errors:
            self.add_error("to_list", "To is required while this email is enabled.")
        if cleaned.get("merge_with_project") and not (cleaned.get("depot") or "").strip():
            self.add_error("merge_with_project", "Only depot rows can be merged with the project list.")
        return cleaned


@admin.register(EmailUseCase)
class EmailUseCaseAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "module", "is_project_scoped", "is_active", "sort_order")
    list_filter = ("module", "is_project_scoped", "is_active")
    search_fields = ("name", "code", "description")
    list_editable = ("is_active", "sort_order")
    ordering = ("module", "sort_order")


@admin.register(EmailRecipientRule)
class EmailRecipientRuleAdmin(admin.ModelAdmin):
    """Edits here are written to the same audit trail as the Email Recipients page."""

    form = EmailRecipientRuleForm
    list_display = (
        "project_display", "depot_display", "use_case", "to_count", "cc_count", "bcc_count",
        "is_enabled", "updated_by", "updated_at",
    )
    list_filter = ("project", "use_case", "is_enabled")
    search_fields = ("depot", "use_case__code", "use_case__name", "project__name")
    list_select_related = ("project", "use_case", "updated_by")
    readonly_fields = ("updated_by", "created_at", "updated_at")
    autocomplete_fields = ()
    fieldsets = (
        (None, {"fields": ("project", "depot", "use_case", "is_enabled", "merge_with_project")}),
        ("Recipients (JSON lists of email addresses)", {"fields": ("to_list", "cc_list", "bcc_list")}),
        ("Audit", {"fields": ("updated_by", "created_at", "updated_at")}),
    )

    @admin.display(description="Project", ordering="project__name")
    def project_display(self, obj):
        return obj.project.name if obj.project_id else "General"

    @admin.display(description="Depot", ordering="depot")
    def depot_display(self, obj):
        return obj.depot or "All depots"

    @admin.display(description="To")
    def to_count(self, obj):
        return len(obj.to_list or [])

    @admin.display(description="CC")
    def cc_count(self, obj):
        return len(obj.cc_list or [])

    @admin.display(description="BCC")
    def bcc_count(self, obj):
        return len(obj.bcc_list or [])

    def _log(self, rule, action, old, new, user):
        EmailRecipientRuleHistory.objects.create(
            rule=rule if action != EmailRecipientRuleHistory.ACTION_DELETED else None,
            project_name=rule.project.name if rule.project_id else "General",
            depot=rule.depot,
            use_case_code=rule.use_case.code,
            action=action,
            old_value=old,
            new_value=new,
            changed_by=user,
        )

    def save_model(self, request, obj, form, change):
        old = None
        if change:
            old = EmailRecipientRule.objects.get(pk=obj.pk).snapshot()
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
        new = obj.snapshot()
        if not change:
            self._log(obj, EmailRecipientRuleHistory.ACTION_CREATED, None, new, request.user)
        elif old != new:
            self._log(obj, EmailRecipientRuleHistory.ACTION_UPDATED, old, new, request.user)

    def delete_model(self, request, obj):
        self._log(obj, EmailRecipientRuleHistory.ACTION_DELETED, obj.snapshot(), None, request.user)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset.select_related("project", "use_case"):
            self._log(obj, EmailRecipientRuleHistory.ACTION_DELETED, obj.snapshot(), None, request.user)
        super().delete_queryset(request, queryset)


@admin.register(EmailRecipientRuleHistory)
class EmailRecipientRuleHistoryAdmin(admin.ModelAdmin):
    """Read-only audit trail."""

    list_display = ("changed_at", "changed_by", "project_name", "depot", "use_case_code", "action")
    list_filter = ("action", "project_name", "use_case_code")
    search_fields = ("project_name", "depot", "use_case_code", "changed_by__username")
    date_hierarchy = "changed_at"
    list_select_related = ("changed_by",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
