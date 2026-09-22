from django.contrib import admin
from django.utils.html import format_html
from import_export import resources, fields
from import_export.admin import ImportExportModelAdmin
from import_export.widgets import DateWidget
from dateutil import parser
from .models import BatterySwapHistory, BatteryMaster, BatteryUsageHistory, ChargerMaster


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
            'manufacturer',
            'chemistry',
            'manufacturing_date',
            'manufacturing_batch',
            'nominal_voltage_v',
            'nominal_capacity_ah',
            'nominal_energy_kwh',
            'usable_energy_kwh',
            'status',
            'battery_passport_id',
            'battery_identification_code',
            'responsible_economic_operator_id',
            'manufacturing_place',
            'battery_category',
            'battery_weight_kg',
            'eu_declaration_of_conformity',
            'eu_declaration_of_conformity_id',
            'test_reports_results',
            'separate_collection_symbol',
            'labels_symbols_meaning',
            'cadmium_lead_symbol',
            'critical_raw_materials',
            'component_materials_name',
            'component_materials_cas_number',
            'component_materials_composition_percent',
            'hazardous_substances_name',
            'hazardous_substances_hazard_class',
            'hazardous_substances_identifiers',
            'hazardous_substances_location',
            'hazardous_substances_concentration_range',
            'substances_impact_statement',
            'carbon_footprint_kg_per_kwh',
            'carbon_footprint_share_raw_material',
            'carbon_footprint_share_manufacturing',
            'carbon_footprint_share_distribution',
            'carbon_footprint_share_end_of_life',
            'carbon_footprint_performance_class',
            'carbon_footprint_study_link',
            'due_diligence_report_info',
            'third_party_supply_chain_assurances',
            'eu_taxonomy_disclosure_statement',
            'sustainability_report',
            'removal_manual',
            'disassembly_dismantling_manual',
            'spare_parts_supplier_address',
            'spare_parts_supplier_email',
            'spare_parts_supplier_web',
            'component_part_numbers',
            'extinguishing_agent',
            'safety_measures_instructions',
            'recycled_nickel_preconsumer_percent',
            'recycled_cobalt_preconsumer_percent',
            'recycled_lithium_preconsumer_percent',
            'recycled_lead_preconsumer_percent',
            'recycled_nickel_postconsumer_percent',
            'recycled_cobalt_postconsumer_percent',
            'recycled_lithium_postconsumer_percent',
            'recycled_lead_postconsumer_percent',
            'renewable_content_percent',
            'eol_role_waste_prevention',
            'eol_role_separate_collection',
            'eol_collection_takeback_info',
            'certified_usable_battery_energy_kwh',
            'initial_self_discharge_rate_percent_per_month',
            'rated_capacity_ah',
            'minimum_voltage_v',
            'maximum_voltage_v',
            'original_power_capability_w',
            'max_permitted_battery_power_w',
            'power_to_energy_ratio_percent',
            'initial_round_trip_efficiency_percent',
            'round_trip_efficiency_at_50pct_cycle_life_percent',
            'initial_internal_resistance_cell_ohm',
            'initial_internal_resistance_pack_ohm',
            'initial_internal_resistance_module_ohm',
            'expected_cycle_life',
            'cycle_life_reference_test',
            'cycle_life_test_c_rate',
            'capacity_threshold_for_exhaustion_percent',
            'soce_threshold_for_exhaustion_percent',
            'warranty_period_years',
            'date_put_into_service',
            'temp_range_idle_lower_c',
            'temp_range_idle_upper_c',
            'created_at',
            'updated_at',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


class BatteryUsageHistoryResource(resources.ModelResource):
    """Resource class for BatteryUsageHistory import/export functionality"""

    class Meta:
        model = BatteryUsageHistory
        import_id_fields = ['battery', 'date']
        fields = (
            'id',
            'battery',
            'date',
            'distance_km',
            'energy_charged_kwh',
            'energy_discharged_kwh',
            'cycle_count',
            'soh_percent',
            'capacity_kwh',
            'max_temperature',
            'min_temperature',
            'thermal_event_count',
            'created_at',
            'updated_at',
        )
        export_order = fields
        skip_unchanged = True
        report_skipped = True


class ChargerMasterResource(resources.ModelResource):
    """Resource class for ChargerMaster import/export functionality"""

    date_of_purchase = fields.Field(
        column_name='date_of_purchase',
        attribute='date_of_purchase',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )
    warranty_start_date = fields.Field(
        column_name='warranty_start_date',
        attribute='warranty_start_date',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )
    warranty_end_date = fields.Field(
        column_name='warranty_end_date',
        attribute='warranty_end_date',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )
    amc_start_date = fields.Field(
        column_name='amc_start_date',
        attribute='amc_start_date',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )
    amc_end_date = fields.Field(
        column_name='amc_end_date',
        attribute='amc_end_date',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )
    insurance_start_date = fields.Field(
        column_name='insurance_start_date',
        attribute='insurance_start_date',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )
    insurance_end_date = fields.Field(
        column_name='insurance_end_date',
        attribute='insurance_end_date',
        widget=FlexibleDateWidget(format='%m/%d/%Y')
    )

    class Meta:
        model = ChargerMaster
        import_id_fields = ['charger_serial_number']
        fields = (
            'id',
            'project_name',
            'charger_oem',
            'billing_entity',
            'charger_serial_number',
            'charger_capacity',
            'charger_cost',
            'date_of_purchase',
            'warranty_start_date',
            'warranty_term',
            'warranty_end_date',
            'amc_status',
            'amc_cost',
            'amc_tenure_years',
            'amc_start_date',
            'amc_end_date',
            'insurance_status',
            'insurance_tenure_years',
            'insurance_start_date',
            'insurance_end_date',
            'remarks',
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
        'manufacturer',
        'chemistry',
        'status',
        'updated_at',
    )

    list_filter = (
        'model',
        'depot',
        'chemistry',
        'status',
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
        'manufacturer',
        'chemistry',
        'manufacturing_batch',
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
        ('Battery Specifications', {
            'fields': (
                'manufacturer',
                'chemistry',
                'manufacturing_date',
                'manufacturing_batch',
                'nominal_voltage_v',
                'nominal_capacity_ah',
                'nominal_energy_kwh',
                'usable_energy_kwh',
                'status',
            )
        }),
        ('Battery Passport (EU Battery Regulation)', {
            'fields': (
                'battery_passport_id',
                'battery_identification_code',
                'responsible_economic_operator_id',
                'manufacturing_place',
                'battery_category',
                'battery_weight_kg',
                'eu_declaration_of_conformity',
                'eu_declaration_of_conformity_id',
                'test_reports_results',
                'separate_collection_symbol',
                'labels_symbols_meaning',
                'cadmium_lead_symbol',
                'critical_raw_materials',
                'component_materials_name',
                'component_materials_cas_number',
                'component_materials_composition_percent',
                'hazardous_substances_name',
                'hazardous_substances_hazard_class',
                'hazardous_substances_identifiers',
                'hazardous_substances_location',
                'hazardous_substances_concentration_range',
                'substances_impact_statement',
                'carbon_footprint_kg_per_kwh',
                'carbon_footprint_share_raw_material',
                'carbon_footprint_share_manufacturing',
                'carbon_footprint_share_distribution',
                'carbon_footprint_share_end_of_life',
                'carbon_footprint_performance_class',
                'carbon_footprint_study_link',
                'due_diligence_report_info',
                'third_party_supply_chain_assurances',
                'eu_taxonomy_disclosure_statement',
                'sustainability_report',
                'removal_manual',
                'disassembly_dismantling_manual',
                'spare_parts_supplier_address',
                'spare_parts_supplier_email',
                'spare_parts_supplier_web',
                'component_part_numbers',
                'extinguishing_agent',
                'safety_measures_instructions',
                'recycled_nickel_preconsumer_percent',
                'recycled_cobalt_preconsumer_percent',
                'recycled_lithium_preconsumer_percent',
                'recycled_lead_preconsumer_percent',
                'recycled_nickel_postconsumer_percent',
                'recycled_cobalt_postconsumer_percent',
                'recycled_lithium_postconsumer_percent',
                'recycled_lead_postconsumer_percent',
                'renewable_content_percent',
                'eol_role_waste_prevention',
                'eol_role_separate_collection',
                'eol_collection_takeback_info',
                'certified_usable_battery_energy_kwh',
                'initial_self_discharge_rate_percent_per_month',
                'rated_capacity_ah',
                'minimum_voltage_v',
                'maximum_voltage_v',
                'original_power_capability_w',
                'max_permitted_battery_power_w',
                'power_to_energy_ratio_percent',
                'initial_round_trip_efficiency_percent',
                'round_trip_efficiency_at_50pct_cycle_life_percent',
                'initial_internal_resistance_cell_ohm',
                'initial_internal_resistance_pack_ohm',
                'initial_internal_resistance_module_ohm',
                'expected_cycle_life',
                'cycle_life_reference_test',
                'cycle_life_test_c_rate',
                'capacity_threshold_for_exhaustion_percent',
                'soce_threshold_for_exhaustion_percent',
                'warranty_period_years',
                'date_put_into_service',
                'temp_range_idle_lower_c',
                'temp_range_idle_upper_c',
            ),
            'classes': ('collapse',),
            'description': 'EU Battery Regulation / Battery Pass data dictionary fields. Collapsed by default — optional.',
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


@admin.register(BatteryUsageHistory)
class BatteryUsageHistoryAdmin(ImportExportModelAdmin):
    resource_class = BatteryUsageHistoryResource
    list_display = (
        'battery',
        'date',
        'distance_km',
        'soh_percent',
        'capacity_kwh',
        'cycle_count',
        'thermal_event_count',
    )

    list_filter = (
        'date',
    )

    search_fields = (
        'battery__registration_number',
    )

    date_hierarchy = 'date'

    readonly_fields = ('created_at', 'updated_at')

    list_per_page = 50

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('battery')


@admin.register(ChargerMaster)
class ChargerMasterAdmin(ImportExportModelAdmin):
    resource_class = ChargerMasterResource
    list_display = (
        'project_name',
        'charger_oem',
        'billing_entity',
        'charger_serial_number',
        'charger_capacity',
        'charger_cost',
        'date_of_purchase',
        'warranty_start_date',
        'warranty_end_date',
        'amc_status',
        'amc_start_date',
        'amc_end_date',
        'insurance_status',
        'insurance_start_date',
        'insurance_end_date',
        'depot',
        'updated_at',
    )

    list_filter = (
        'project_name',
        'charger_oem',
        'amc_status',
        'insurance_status',
        'depot',
        'created_at',
        'updated_at',
    )

    search_fields = (
        'project_name',
        'charger_oem',
        'billing_entity',
        'charger_serial_number',
        'depot',
    )

    readonly_fields = ('created_at', 'updated_at')

    fieldsets = (
        ('Project & Vendor', {
            'fields': (
                'project_name',
                'charger_oem',
                'billing_entity',
                'depot',
            )
        }),
        ('Charger Details', {
            'fields': (
                'charger_serial_number',
                'charger_capacity',
                'charger_cost',
                'date_of_purchase',
            )
        }),
        ('Warranty', {
            'fields': (
                'warranty_start_date',
                'warranty_term',
                'warranty_end_date',
            )
        }),
        ('AMC', {
            'fields': (
                'amc_status',
                'amc_cost',
                'amc_tenure_years',
                'amc_start_date',
                'amc_end_date',
            )
        }),
        ('Insurance', {
            'fields': (
                'insurance_status',
                'insurance_tenure_years',
                'insurance_start_date',
                'insurance_end_date',
            )
        }),
        ('Remarks', {
            'fields': ('remarks',)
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
