from django.contrib import admin
from import_export import resources
from import_export.admin import ImportExportModelAdmin
from .models import DailyLog, CalculatedTrip
from .models import RecomputeRun


class DailyLogResource(resources.ModelResource):
    class Meta:
        model = DailyLog
        import_id_fields = ['id']
        fields = (
            'id', 'log_date', 'driver_id', 'lr', 'from_location', 'trailer_no', 'horse_no',
            'trailer_oem', 'delivery_no', 'tonnage_load', 'toll_paid_manawar_jhulwania',
            'driver_id_jhulwania', 'trailer_no_jhulwania', 'horse_no_jhulwania',
            'toll_paid_jhulwania_dhule', 'tonnage_unload', 'maintenance', 'created_by', 'created_at', 'updated_at'
        )
        export_order = fields


@admin.register(DailyLog)
class DailyLogAdmin(ImportExportModelAdmin):
    resource_class = DailyLogResource
    
    list_display = (
        'log_date', 'horse_no', 'trailer_no', 'driver_id', 'from_location',
        'tonnage_load', 'tonnage_unload', 'created_by', 'created_at'
    )
    
    list_filter = ('log_date', 'from_location', 'trailer_oem', 'created_at')
    
    search_fields = (
        'horse_no', 'trailer_no', 'driver_id', 'lr', 'delivery_no',
        'driver_id_jhulwania', 'trailer_no_jhulwania', 'horse_no_jhulwania'
    )
    
    date_hierarchy = 'log_date'
    
    readonly_fields = ('created_at', 'updated_at', 'created_by')
    
    fieldsets = (
        ('Log Information', {
            'fields': ('log_date',)
        }),
        ('Manawar to Jhulwania', {
            'fields': (
                'driver_id', 'lr', 'from_location', 'trailer_no', 'horse_no',
                'trailer_oem', 'delivery_no', 'tonnage_load', 'toll_paid_manawar_jhulwania'
            )
        }),
        ('Jhulwania Details', {
            'fields': (
                'driver_id_jhulwania', 'trailer_no_jhulwania', 'horse_no_jhulwania',
                'toll_paid_jhulwania_dhule'
            )
        }),
        ('Unload & Maintenance', {
            'fields': ('tonnage_unload', 'maintenance')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def save_model(self, request, obj, form, change):
        if not change:  # If creating new object
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(RecomputeRun)
class RecomputeRunAdmin(admin.ModelAdmin):
    list_display = (
        'started_at', 'month', 'target_day', 'status', 'lookback_days',
        'deleted_count', 'saved_count', 'calculated_trips', 'raw_rows', 'telemetry_rows', 'duration_seconds'
    )
    list_filter = ('status', 'month',)
    search_fields = ('vehicle_no', 'error_message')
    readonly_fields = ('started_at', 'ended_at')

@admin.register(CalculatedTrip)
class CalculatedTripAdmin(admin.ModelAdmin):
    list_display = (
        'vehicle_no', 'log_date', 'manawar_in_time', 'dhar_reach_time',
        'total_distance_km', 'total_kwh', 'vehicle_total_trip_time', 'calculated_at'
    )
    
    list_filter = ('log_date', 'vehicle_no', 'calculated_at')
    
    search_fields = ('vehicle_no',)
    
    readonly_fields = ('calculated_at', 'updated_at', 'raw_data')
    
    date_hierarchy = 'log_date'
    
    fieldsets = (
        ('Trip Identification', {
            'fields': ('vehicle_no', 'log_date', 'calculated_at', 'updated_at')
        }),
        ('Manawar (Start)', {
            'fields': (
                'manawar_in_time', 'manawar_out_time', 'start_soc', 'trip_start_km', 'closing_soc',
                'dhar_charging_start_date', 'dhar_charging_start_time', 'dhar_charging_end_time',
                'dhar_kwh', 'dhar_charging_duration', 'manawar_loading_time'
            )
        }),
        ('Julwaniya', {
            'fields': (
                'julwaniya_entry_time', 'julwaniya_exit_time', 'closing_km_julwaniya',
                'end_soc_julwaniya', 'start_soc_julwaniya', 'closing_soc_julwaniya',
                'julwaniya_charging_start_date', 'julwaniya_charging_start_time',
                'julwaniya_charging_end_time', 'julwaniya_kwh', 'julwaniya_charging_duration',
                'idle_time_julwaniya', 'start_km_after_julwaniya'
            )
        }),
        ('Dhule', {
            'fields': (
                'dhule_entry_time', 'dhule_exit_time', 'closing_km_dhule',
                'end_soc_dhule', 'start_soc_dhule', 'closing_soc_dhule',
                'dhule_charging_start_date', 'dhule_charging_start_time', 'dhule_charging_end_time',
                'dhule_kwh', 'dhule_charging_duration', 'idle_time_dhule'
            )
        }),
        ('Return Journey', {
            'fields': (
                'km_return_julwaniya', 'end_soc_return', 'start_soc_return', 'closing_soc_return',
                'julwaniya_entry_time_return', 'julwaniya_exit_time_return',
                'julwaniya_return_charging_start_date', 'julwaniya_return_charging_start_time',
                'julwaniya_return_charging_end_time', 'julwaniya_return_kwh',
                'julwaniya_return_charging_duration', 'dhar_reach_time', 'trip_closed_km'
            )
        }),
        ('Totals', {
            'fields': (
                'all_station_total_charging_hours', 'vehicle_total_trip_time',
                'total_distance_km', 'total_kwh', 'efficiency_kwh_per_km'
            )
        }),
        ('Raw Data', {
            'fields': ('raw_data',),
            'classes': ('collapse',)
        })
    )
