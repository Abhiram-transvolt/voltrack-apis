from django.contrib import admin
from django.utils.html import format_html
from import_export import resources, fields
from import_export.admin import ImportExportModelAdmin
from import_export.widgets import DateWidget
from dateutil import parser
from .models import BatterySwapHistory, BatteryMaster


class FlexibleDateWidget(DateWidget):
    """Custom date widget that can parse multiple date formats"""
    
    def clean(self, value, row=None, *args, **kwargs):
        if not value:
            return None
        
        # Try to parse various date formats
        try:
            # Use dateutil parser for flexible date parsing
            parsed_date = parser.parse(str(value), dayfirst=True)
            return parsed_date.date()
        except (ValueError, TypeError, parser.ParserError):
            # If parsing fails, try parent class method
            try:
                return super().clean(value, row, *args, **kwargs)
            except:
                return None


class BatterySwapHistoryResource(resources.ModelResource):
    """Resource class for import/export functionality with flexible date parsing"""
    
    date_of_received = fields.Field(
        column_name='date_of_received',
        attribute='date_of_received',
        widget=FlexibleDateWidget(format='%d/%m/%Y')
    )
    
    date_of_battery_fitment = fields.Field(
        column_name='date_of_battery_fitment',
        attribute='date_of_battery_fitment',
        widget=FlexibleDateWidget(format='%d/%m/%Y')
    )
    
    class Meta:
        model = BatterySwapHistory
        import_id_fields = ['vehicle_no', 'new_serial_number', 'date_of_battery_fitment']
        fields = (
            'id',
            'date_of_received',
            'part_no',
            'new_serial_number',
            'old_serial_number',
            'supplier_name',
            'date_of_battery_fitment',
            'vehicle_no',
            'kms',
            'pack_no',
            'bus_model',
            'location',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


class BatteryMasterResource(resources.ModelResource):
    """Resource class for BatteryMaster import/export functionality"""
    
    class Meta:
        model = BatteryMaster
        import_id_fields = ['registration_number']
        fields = (
            'id',
            'registration_number',
            'chassis_no',
            'battery_pack_a',
            'battery_pack_b',
            'battery_pack_c',
            'physical_check_pack_a',
            'physical_check_pack_b',
            'physical_check_pack_c',
            'model',
            'depot',
            'created_at',
            'updated_at',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


@admin.register(BatterySwapHistory)
class BatterySwapHistoryAdmin(ImportExportModelAdmin):
    resource_class = BatterySwapHistoryResource
    list_display = (
        'vehicle_no',
        'formatted_date_of_received',
        'formatted_date_of_fitment',
        'new_serial_number',
        'old_serial_number',
        'supplier_name',
        'kms',
        'pack_no',
        'bus_model',
        'location',
    )
    
    list_filter = (
        'date_of_battery_fitment',
        'date_of_received',
        'supplier_name',
        'bus_model',
        'location',
    )
    
    search_fields = (
        'vehicle_no',
        'new_serial_number',
        'old_serial_number',
        'part_no',
        'supplier_name',
    )
    
    date_hierarchy = 'date_of_battery_fitment'
    
    readonly_fields = ('created_at', 'updated_at')
    
    fieldsets = (
        ('Battery Information', {
            'fields': (
                'part_no',
                'new_serial_number',
                'old_serial_number',
                'pack_no',
            )
        }),
        ('Supplier Details', {
            'fields': (
                'supplier_name',
                'date_of_received',
            )
        }),
        ('Vehicle & Fitment Details', {
            'fields': (
                'vehicle_no',
                'date_of_battery_fitment',
                'kms',
                'bus_model',
                'location',
            )
        }),
        ('System Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    list_per_page = 50
    
    def formatted_date_of_received(self, obj):
        """Display date of received in DD/MM/YYYY format"""
        if obj.date_of_received:
            return obj.date_of_received.strftime('%d/%m/%Y')
        return '-'
    formatted_date_of_received.short_description = 'Date Received'
    formatted_date_of_received.admin_order_field = 'date_of_received'
    
    def formatted_date_of_fitment(self, obj):
        """Display date of fitment in DD/MM/YYYY format"""
        return obj.date_of_battery_fitment.strftime('%d/%m/%Y')
    formatted_date_of_fitment.short_description = 'Date of Fitment'
    formatted_date_of_fitment.admin_order_field = 'date_of_battery_fitment'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related()


@admin.register(BatteryMaster)
class BatteryMasterAdmin(ImportExportModelAdmin):
    resource_class = BatteryMasterResource
    list_display = (
        'registration_number',
        'chassis_no',
        'battery_pack_a',
        'battery_pack_b',
        'battery_pack_c',
        'physical_check_pack_a',
        'physical_check_pack_b',
        'physical_check_pack_c',
        'model',
        'depot',
        'updated_at',
    )
    
    list_filter = (
        'model',
        'depot',
        'created_at',
        'updated_at',
    )
    
    search_fields = (
        'registration_number',
        'chassis_no',
        'battery_pack_a',
        'battery_pack_b',
        'battery_pack_c',
        'physical_check_pack_a',
        'physical_check_pack_b',
        'physical_check_pack_c',
    )
    
    readonly_fields = ('created_at', 'updated_at')
    
    fieldsets = (
        ('Vehicle Information', {
            'fields': (
                'registration_number',
                'chassis_no',
                'model',
                'depot',
            )
        }),
        ('Battery Pack Serial Numbers', {
            'fields': (
                'battery_pack_a',
                'battery_pack_b',
                'battery_pack_c',
            )
        }),
        ('Physical Check Values', {
            'fields': (
                'physical_check_pack_a',
                'physical_check_pack_b',
                'physical_check_pack_c',
            )
        }),
        ('System Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    list_per_page = 50
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related()
