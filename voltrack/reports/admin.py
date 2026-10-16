from django.contrib import admin
from import_export import resources, fields
from import_export.admin import ImportExportModelAdmin
from .models.top_and_worst_performer import TopWorstPerformer
from .models.performance_detailed import PerformanceDetail
from .models.high_temperature_events import HighTemperatureEvent
from .models.report_export_job import ReportExportJob


class TopWorstPerformerResource(resources.ModelResource):
    """
    Resource class for TopWorstPerformer import/export functionality
    """
    class Meta:
        model = TopWorstPerformer
        import_id_fields = ['registration_number', 'performance_type', 'spv']
        fields = (
            'id',
            'registration_number',
            'vendor',
            'spv',
            'high_temp_count',
            'temp_diff_count',
            'voltage_diff_count',
            'soc_event_count',
            'total_events',
            'rank_within_spv',
            'performance_type',
            'created_at',
            'updated_at',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


@admin.register(TopWorstPerformer)
class TopWorstPerformerAdmin(ImportExportModelAdmin):
    resource_class = TopWorstPerformerResource
    list_display = (
        'registration_number',
        'vendor',
        'spv',
        'performance_type',
        'rank_within_spv',
        'total_events',
        'created_at',
    )
    list_filter = ('performance_type', 'vendor', 'spv', 'created_at')
    search_fields = ('registration_number', 'vendor', 'spv')
    readonly_fields = ('created_at', 'updated_at')
    fieldsets = (
        ('Vehicle Information', {
            'fields': ('registration_number', 'vendor', 'spv')
        }),
        ('Event Counts', {
            'fields': (
                'high_temp_count',
                'temp_diff_count',
                'voltage_diff_count',
                'soc_event_count',
                'total_events',
            )
        }),
        ('Ranking', {
            'fields': ('rank_within_spv', 'performance_type')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


class PerformanceDetailResource(resources.ModelResource):
    """
    Resource class for PerformanceDetail import/export functionality
    """
    class Meta:
        model = PerformanceDetail
        import_id_fields = ['registration_number', 'spv']
        fields = (
            'id',
            'registration_number',
            'vendor',
            'spv',
            'high_temp_count',
            'temp_diff_count',
            'voltage_diff_count',
            'soc_jump_drops_event_count',
            'total_events',
            'rank_within_spv',
            'created_at',
            'updated_at',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


@admin.register(PerformanceDetail)
class PerformanceDetailAdmin(ImportExportModelAdmin):
    resource_class = PerformanceDetailResource
    list_display = (
        'registration_number',
        'vendor',
        'spv',
        'rank_within_spv',
        'total_events',
        'created_at',
    )
    list_filter = ('vendor', 'spv', 'created_at')
    search_fields = ('registration_number', 'vendor', 'spv')
    readonly_fields = ('total_events', 'created_at', 'updated_at')
    fieldsets = (
        ('Vehicle Information', {
            'fields': ('registration_number', 'vendor', 'spv')
        }),
        ('Event Counts', {
            'fields': (
                'high_temp_count',
                'temp_diff_count',
                'voltage_diff_count',
                'soc_jump_drops_event_count',
                'total_events',
            )
        }),
        ('Ranking', {
            'fields': ('rank_within_spv',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


class HighTemperatureEventResource(resources.ModelResource):
    """
    Resource class for HighTemperatureEvent import/export functionality
    """
    class Meta:
        model = HighTemperatureEvent
        import_id_fields = ['registration_number', 'max_temp_time']
        fields = (
            'id',
            'registration_number',
            'max_temperature',
            'min_temperature',
            'max_temp_pack_a',
            'max_temp_pack_b',
            'max_temp_pack_c',
            'min_temp_pack_a',
            'min_temp_pack_b',
            'min_temp_pack_c',
            'max_temp_time',
            'max_temp_time_pack_a',
            'max_temp_time_pack_b',
            'max_temp_time_pack_c',
            'status',
            'high_temp_readings_count',
            'high_temp_duration',
            'vendor',
            'spv',
            'created_at',
            'updated_at',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


@admin.register(HighTemperatureEvent)
class HighTemperatureEventAdmin(ImportExportModelAdmin):
    resource_class = HighTemperatureEventResource
    list_display = (
        'registration_number',
        'vendor',
        'spv',
        'status',
        'max_temperature',
        'max_temp_time',
        'high_temp_duration',
        'created_at',
    )
    list_filter = ('status', 'vendor', 'spv', 'created_at')
    search_fields = ('registration_number', 'vendor', 'spv')
    readonly_fields = ('created_at', 'updated_at')
    fieldsets = (
        ('Vehicle Information', {
            'fields': ('registration_number', 'vendor', 'spv')
        }),
        ('Overall Temperature', {
            'fields': ('max_temperature', 'min_temperature')
        }),
        ('Pack A Temperature', {
            'fields': ('max_temp_pack_a', 'min_temp_pack_a', 'max_temp_time_pack_a'),
            'classes': ('collapse',)
        }),
        ('Pack B Temperature', {
            'fields': ('max_temp_pack_b', 'min_temp_pack_b', 'max_temp_time_pack_b'),
            'classes': ('collapse',)
        }),
        ('Pack C Temperature', {
            'fields': ('max_temp_pack_c', 'min_temp_pack_c', 'max_temp_time_pack_c'),
            'classes': ('collapse',)
        }),
        ('Event Details', {
            'fields': (
                'status',
                'max_temp_time',
                'high_temp_readings_count',
                'high_temp_duration',
            )
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(ReportExportJob)
class ReportExportJobAdmin(admin.ModelAdmin):
    """
    Battery Intervention Report downloads built in the background. Rows are created by
    the app when a user requests a report, so they are read-only here; deleting a row
    also removes its stored file.
    """
    list_display = (
        'id',
        'user',
        'report_type',
        'status',
        'row_count',
        'file_name',
        'notified_at',
        'created_at',
    )
    list_filter = ('status', 'report_type', 'created_at')
    search_fields = ('user__username', 'user__email', 'file_name', 'celery_task_id')
    date_hierarchy = 'created_at'
    list_select_related = ('user',)
    ordering = ('-created_at',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @staticmethod
    def _remove_file(job):
        from django.core.files.storage import default_storage

        if job.file_path:
            try:
                default_storage.delete(job.file_path)
            except Exception:  # a missing or unreachable file must not block deleting the row
                pass

    def delete_model(self, request, obj):
        self._remove_file(obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for job in queryset:
            self._remove_file(job)
        super().delete_queryset(request, queryset)

