from django.contrib import admin
from django.utils import timezone
from import_export.admin import ImportExportModelAdmin
from import_export import resources

from .models.batteryInterventionLogs import (
    BatteryInterventionAttachment,
    BatteryInterventionLog,
    InterventionAutoCloseRule,
    InterventionDetectionRule,
    InterventionStatusChange,
)
from .models.resolver_name import ResolverName
from .models.fault_models.fault_master import FaultMaster


# -------------------- RESOURCE --------------------
class BatteryInterventionLogResource(resources.ModelResource):
    class Meta:
        model = BatteryInterventionLog
        skip_unchanged = True
        report_skipped = True
        import_id_fields = ('issue_id',)

    def _user_label(self, user):
        if not user:
            return ''
        return user.get_full_name() or user.username

    def dehydrate_reported_by(self, obj):
        return self._user_label(obj.reported_by)

    def dehydrate_last_updated_by(self, obj):
        return self._user_label(obj.last_updated_by)

    def dehydrate_closed_by(self, obj):
        return self._user_label(obj.closed_by)


class BatteryInterventionAttachmentInline(admin.TabularInline):
    model = BatteryInterventionAttachment
    extra = 0
    fields = ('file', 'description', 'uploaded_by', 'uploaded_at')
    readonly_fields = ('uploaded_by', 'uploaded_at')


# -------------------- ADMIN --------------------
class InterventionStatusChangeInline(admin.TabularInline):
    """Who moved the log to which status, and when (read only)."""
    model = InterventionStatusChange
    extra = 0
    can_delete = False
    fields = ('changed_at', 'from_status', 'to_status', 'note', 'changed_by')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(InterventionStatusChange)
class InterventionStatusChangeAdmin(admin.ModelAdmin):
    """Audit trail of every status change on a battery intervention. Read only."""

    list_display = ('changed_at', 'issue_id', 'vehicle_number', 'from_status', 'to_status', 'changed_by')
    list_filter = ('to_status', 'from_status', 'changed_at', 'log__depot')
    search_fields = ('log__issue_id', 'log__vehicle_number', 'changed_by__username',
                     'changed_by__first_name', 'changed_by__last_name')
    date_hierarchy = 'changed_at'
    list_select_related = ('log', 'changed_by')
    ordering = ('-changed_at', '-id')
    list_per_page = 50

    @admin.display(description='Issue ID', ordering='log__issue_id')
    def issue_id(self, obj):
        return obj.log.issue_id

    @admin.display(description='Vehicle', ordering='log__vehicle_number')
    def vehicle_number(self, obj):
        return obj.log.vehicle_number

    # A history entry is a record of what happened: nobody adds, edits or deletes it by hand
    # (it is removed only together with its ticket).
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BatteryInterventionLog)
class BatteryInterventionLogAdmin(ImportExportModelAdmin): 
    """Admin interface for Battery Intervention Logs"""

    resource_class = BatteryInterventionLogResource 
    inlines = (BatteryInterventionAttachmentInline, InterventionStatusChangeInline)

    list_select_related = ('reported_by', 'last_updated_by', 'closed_by')

    list_display = (
        'issue_id',
        'vehicle_number',
        'alarm_type',
        'resolved_by',
        'severity',
        'priority',
        'status',
        'issue_reported_date',
        'issue_resolved_date',
        'effectiveness_check',
        'depot',
        'project_depot',
        'downtime_hours',
        "reported_by",
        "last_updated_by",
    )

    list_filter = (
        'alarm_type',
        'severity',
        'priority',
        'status',
        'rca_category',
        'effectiveness_check',
        'depot',
        'project_depot',
        'issue_reported_date',
        'issue_resolved_date',
    )

    search_fields = (
        'issue_id',
        'vehicle_number',
        'vehicle_model',
        'battery_pack_id_serial_number',
        'asset_tag',
        'fault_code',
        'owner',
        'rca_methodology',
        'depot',
        'project_depot',
        'issue',
        'cause',
        'solution',
        'remarks',
        'resolved_by',
        'reported_by__username',
        'reported_by__first_name',
        'reported_by__last_name',
        'last_updated_by__username',
        'closed_by__username',
        'reported_by',
    )

    readonly_fields = (
        'issue_id',
        'reported_by',
        'last_updated_by',
        'closed_by',
        'created_at',
        'updated_at',
    )

    fieldsets = (
        ('Issue Identification', {
            'fields': ('issue_id', 'vehicle_number', 'alarm_type', 'severity', 'status')
        }),
        ('Asset & Ownership', {
            'fields': (
                'battery_pack_id_serial_number',
                'asset_tag',
                'affected_quantity',
                'fault_code',
                'target_closure_date',
                'owner',
                'reinspection_date',
            )
        }),
        ('Reporting & Ownership', {
            'fields': ('issue_reported_date', 'issue_resolved_date', 'reported_by', 'last_updated_by', 'resolved_by', 'closed_by')
        }),
        ('Issue Details', {
            'fields': ('issue', 'cause', 'rca_methodology', 'rca_category', 'solution')
        }),
        ('Vehicle Information', {
            'fields': ('vehicle_model', 'depot',"project_depot")
        }),
        ('Resolution & RCA', {
            'fields': ('observation', 'preventive_measures', 'effectiveness_check', 'effectiveness_review_date', 'review_date_30', 'review_date_60', 'downtime_hours')
        }),
        ('Remarks', {
            'fields': ('remarks',)
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    ordering = ['-issue_reported_date']
    date_hierarchy = 'issue_reported_date'

    actions = ['mark_as_resolved', 'mark_as_closed']

    def save_model(self, request, obj, form, change):
        if not obj.pk and not obj.reported_by:
            obj.reported_by = request.user
        obj.last_updated_by = request.user
        if obj.status == 'closed' and not obj.closed_by:
            obj.closed_by = request.user
        obj.save(user=request.user)

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for instance in instances:
            if isinstance(instance, BatteryInterventionAttachment) and not instance.uploaded_by:
                instance.uploaded_by = request.user
            instance.save()

        for instance in formset.deleted_objects:
            instance.delete()

        formset.save_m2m()

    # -------------------- ACTIONS --------------------
    def mark_as_resolved(self, request, queryset):
        updated = 0
        for obj in queryset:
            obj.status = 'resolved'
            if not obj.issue_resolved_date:
                obj.issue_resolved_date = timezone.localdate()
            obj.save(user=request.user)
            updated += 1
        self.message_user(request, f'{updated} alarm(s) marked as resolved.')

    mark_as_resolved.short_description = 'Mark selected as Resolved'

    def mark_as_closed(self, request, queryset):
        updated = 0
        for obj in queryset:
            obj.status = 'closed'
            if not obj.issue_resolved_date:
                obj.issue_resolved_date = timezone.localdate()
            obj.save(user=request.user)
            updated += 1
        self.message_user(request, f'{updated} alarm(s) marked as closed.')

    mark_as_closed.short_description = 'Mark selected as Closed'


# -------------------- INTERVENTION AUTO-DETECTION RULE (singleton) --------------------
@admin.register(InterventionDetectionRule)
class InterventionDetectionRuleAdmin(admin.ModelAdmin):
    """Thresholds the daily auto-scan uses. Changes apply from the next run."""

    list_display = ('window_days', 'jump_drop_threshold', 'voltage_diff_threshold', 'top_n_per_alarm', 'updated_by', 'updated_at')
    fields = ('window_days', 'jump_drop_threshold', 'voltage_diff_threshold', 'top_n_per_alarm', 'updated_by', 'updated_at')
    readonly_fields = ('updated_by', 'updated_at')

    def has_add_permission(self, request):
        return not InterventionDetectionRule.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        obj.save()


# -------------------- INTERVENTION AUTO-CLOSE RULE (singleton) --------------------
@admin.register(InterventionAutoCloseRule)
class InterventionAutoCloseRuleAdmin(admin.ModelAdmin):
    """Singleton config editable here or from the Battery Intervention Report page."""

    list_display = ('enabled', 'days', 'updated_by', 'updated_at')
    fields = ('enabled', 'days', 'updated_by', 'updated_at')
    readonly_fields = ('updated_by', 'updated_at')

    def has_add_permission(self, request):
        # Only one row ever exists — block manual "Add" once it's been created.
        return not InterventionAutoCloseRule.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        obj.save()


# -------------------- ATTACHMENT ADMIN --------------------
@admin.register(BatteryInterventionAttachment)
class BatteryInterventionAttachmentAdmin(admin.ModelAdmin):
    """Standalone admin for Battery Intervention Attachments"""

    list_display = (
        'intervention',
        'filename_display',
        'description',
        'uploaded_by',
        'uploaded_at',
    )

    list_filter = (
        'uploaded_at',
        'uploaded_by',
    )

    search_fields = (
        'intervention__issue_id',
        'intervention__vehicle_number',
        'description',
        'uploaded_by__username',
        'uploaded_by__first_name',
        'uploaded_by__last_name',
    )

    readonly_fields = ('uploaded_by', 'uploaded_at', 'intervention')

    ordering = ['-uploaded_at']

    date_hierarchy = 'uploaded_at'

    list_select_related = ('intervention', 'uploaded_by')

    def filename_display(self, obj):
        return obj.file.name.split('/')[-1] if obj.file else '—'
    filename_display.short_description = 'File Name'

    def save_model(self, request, obj, form, change):
        if not obj.uploaded_by:
            obj.uploaded_by = request.user
        super().save_model(request, obj, form, change)


# -------------------- RESOLVER NAMES ADMIN --------------------
@admin.register(ResolverName)
class ResolverNameAdmin(admin.ModelAdmin):
    """
    Manage the curated list of resolver / technician names shown in the
    'Resolved By' dropdown of Battery Intervention Logs.

    Tips:
      • Leave 'Project' blank to make a resolver available across ALL projects.
      • Use 'Team' to group resolvers (e.g. 'JTAC', 'Field', 'Maintenance').
      • 'Designation' is shown next to the name in the dropdown for clarity.
      • Deactivating a name hides it from new entries but preserves history.
    """

    list_display  = ('name', 'kind', 'project', 'team', 'depot', 'designation', 'is_active', 'created_at')
    list_filter   = ('is_active', 'kind', 'project', 'team')
    search_fields = ('name', 'project', 'team', 'depot', 'designation')
    list_editable = ('is_active',)
    ordering      = ('project', 'name')
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Identity', {
            'fields': ('name', 'kind', 'designation'),
        }),
        ('Scope', {
            'description': (
                'Leave Project blank to make this resolver available in ALL projects. '
                'Fill in Project to restrict the resolver to that specific project only.'
            ),
            'fields': ('project', 'team', 'depot'),
        }),
        ('Status', {
            'fields': ('is_active',),
        }),
    )

    def get_readonly_fields(self, request, obj=None):
        # created_at is auto-set; show it only on edit view
        if obj:
            return ('created_at',)
        return ()

class FaultMasterResource(resources.ModelResource):
    class Meta:
        model = FaultMaster
        import_id_fields = ("code",)
        fields = (
            "code",
            "vendor",
            "fault_name",
            "description",
            "system",
            "subsystem",
            "mid",
            "severity",
            "priority",
            "action",
            
        )
        export_order = fields


@admin.register(FaultMaster)
class FaultMasterAdmin(ImportExportModelAdmin):
    resource_class = FaultMasterResource

    list_display = (
        "code",
        "vendor",
        "fault_name",
        "system",
        "subsystem",
        "mid",
        "severity",
        "priority",
    )

    list_filter = (
        "vendor",
        "system",
        "subsystem",
        "severity",
        "priority",
    )

    search_fields = (
        "code",
        "fault_name",
        "description",
        "vendor",
        "system",
        "subsystem",
        "mid",
    )

    ordering = (
        "vendor",
        "code",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
    )

    list_per_page = 50

    fieldsets = (
        (
            "Fault Information",
            {
                "fields": (
                    "code",
                    "vendor",
                    "fault_name",
                    "description",
                )
            },
        ),
        (
            "Classification",
            {
                "fields": (
                    "system",
                    "subsystem",
                    "mid",
                )
            },
        ),
        (
            "Severity",
            {
                "fields": (
                    "severity",
                    "priority",
                    "action",
                )
            },
        ),
        (
            "Audit",
            {
                "classes": ("collapse",),
                "fields": (
                    "created_at",
                    "updated_at",
                ),
            },
        ),
    )        