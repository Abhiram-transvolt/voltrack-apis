from django.contrib import admin
from django.utils import timezone
from import_export.admin import ImportExportModelAdmin
from import_export import resources

from .models.batteryInterventionLogs import (
    BatteryInterventionAttachment,
    BatteryInterventionLog,
)


# -------------------- RESOURCE --------------------
class BatteryInterventionLogResource(resources.ModelResource):
    class Meta:
        model = BatteryInterventionLog
        skip_unchanged = True
        report_skipped = True
        import_id_fields = ('issue_id',)  # 👈 important for updates


class BatteryInterventionAttachmentInline(admin.TabularInline):
    model = BatteryInterventionAttachment
    extra = 0
    fields = ('file', 'description', 'uploaded_by', 'uploaded_at')
    readonly_fields = ('uploaded_by', 'uploaded_at')


# -------------------- ADMIN --------------------
@admin.register(BatteryInterventionLog)
class BatteryInterventionLogAdmin(ImportExportModelAdmin): 
    """Admin interface for Battery Intervention Logs"""

    resource_class = BatteryInterventionLogResource 
    inlines = (BatteryInterventionAttachmentInline,)

    list_select_related = ('reported_by', 'last_updated_by', 'closed_by')

    list_display = (
        'issue_id',
        'vehicle_number',
        'alarm_type',
        'severity',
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
        ('Reporting & Ownership', {
            'fields': ('issue_reported_date', 'issue_resolved_date', 'reported_by', 'last_updated_by', 'resolved_by', 'closed_by')
        }),
        ('Issue Details', {
            'fields': ('issue', 'cause', 'rca_category', 'solution')
        }),
        ('Vehicle Information', {
            'fields': ('vehicle_model', 'depot',"project_depot")
        }),
        ('Resolution & RCA', {
            'fields': ('observation', 'preventive_measures', 'effectiveness_check', 'effectiveness_review_date', 'downtime_hours')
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