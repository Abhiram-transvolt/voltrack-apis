from django.contrib import admin
from .models.batteryInterventionLogs import BatteryInterventionLog


@admin.register(BatteryInterventionLog)
class BatteryInterventionLogAdmin(admin.ModelAdmin):
    """Admin interface for Battery Intervention Logs"""
    
    list_display = (
        'issue_id',
        'vehicle_number',
        'alarm_type',
        'severity',
        'status',
        'issue_reported_date',
        'depot',
        'downtime_hours',
    )
    
    list_filter = (
        'alarm_type',
        'severity',
        'status',
        'depot',
        'issue_reported_date',
    )
    
    search_fields = (
        'issue_id',
        'vehicle_number',
        'vehicle_model',
        'depot',
        'issue',
        'reported_by',
    )
    
    readonly_fields = (
        'issue_id',
        'created_at',
        'updated_at',
    )
    
    fieldsets = (
        ('Issue Identification', {
            'fields': ('issue_id', 'vehicle_number', 'alarm_type', 'severity', 'status')
        }),
        ('Dates', {
            'fields': ('issue_reported_date', 'issue_resolved_date')
        }),
        ('Issue Details', {
            'fields': ('issue', 'cause', 'solution')
        }),
        ('Vehicle Information', {
            'fields': ('vehicle_model', 'depot')
        }),
        ('Resolution', {
            'fields': ('observation', 'preventive_measures', 'downtime_hours')
        }),
        ('Personnel', {
            'fields': ('reported_by', 'resolved_by', 'remarks')
        }),
        ('Metadata', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    ordering = ['-issue_reported_date']
    date_hierarchy = 'issue_reported_date'
    
    actions = ['mark_as_resolved', 'mark_as_closed']
    
    def mark_as_resolved(self, request, queryset):
        """Mark selected alarms as resolved"""
        updated = queryset.update(status='resolved')
        self.message_user(request, f'{updated} alarm(s) marked as resolved.')
    mark_as_resolved.short_description = 'Mark selected as Resolved'
    
    def mark_as_closed(self, request, queryset):
        """Mark selected alarms as closed"""
        updated = queryset.update(status='closed')
        self.message_user(request, f'{updated} alarm(s) marked as closed.')
    mark_as_closed.short_description = 'Mark selected as Closed'
