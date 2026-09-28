import uuid

from django.db import models


class BatteryMaster(models.Model):
    """
    Battery Master model to track battery pack information for vehicles
    """
    registration_number = models.CharField(
        max_length=50,
        unique=True,
        db_index=True,
        verbose_name="Registration Number",
        help_text="Vehicle registration number"
    )
    chassis_no = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Chassis Number",
        help_text="Vehicle chassis number"
    )
    
    # Battery Pack Serial Numbers
    battery_pack_a = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Battery Pack A",
        help_text="Serial number for Battery Pack A"
    )
    battery_pack_b = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Battery Pack B",
        help_text="Serial number for Battery Pack B"
    )
    battery_pack_c = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Battery Pack C",
        help_text="Serial number for Battery Pack C"
    )
    
    # Physical Check Values
    physical_check_pack_a = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Physical Check Pack A",
        help_text="Physical check value for Battery Pack A"
    )
    physical_check_pack_b = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Physical Check Pack B",
        help_text="Physical check value for Battery Pack B"
    )
    physical_check_pack_c = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Physical Check Pack C",
        help_text="Physical check value for Battery Pack C"
    )
    
    # Vehicle Information
    model = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Model",
        help_text="Vehicle model"
    )
    depot = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Depot",
        help_text="Vehicle depot location"
    )
    
    # Battery Specifications
    manufacturer = models.CharField(
        max_length=150,
        blank=True,
        null=True,
        verbose_name="Manufacturer",
        help_text="Battery manufacturer"
    )
    chemistry = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name="Chemistry",
        help_text="Battery chemistry, e.g. LFP, NMC"
    )
    manufacturing_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Manufacturing Date"
    )
    manufacturing_batch = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="Manufacturing Batch"
    )
    nominal_voltage_v = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nominal Voltage (V)"
    )
    nominal_capacity_ah = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nominal Capacity (Ah)"
    )
    nominal_energy_kwh = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Nominal Energy (kWh)",
        help_text="Manufacturer-rated energy — do not derive from voltage x Ah"
    )
    usable_energy_kwh = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Usable Energy (kWh)"
    )
    status = models.CharField(
        max_length=30,
        choices=[
            ("AVAILABLE", "Available"),
            ("INSTALLED", "Installed"),
            ("IN_SERVICE", "In Service"),
            ("RETIRED", "Retired"),
            ("RECYCLED", "Recycled"),
        ],
        default="INSTALLED",
        verbose_name="Status"
    )

    # ==========================================================================
    # Battery Passport (EU Battery Regulation / Battery Pass data dictionary)
    # ==========================================================================

    # -- General battery and manufacturer information --------------------------
    battery_passport_id = models.CharField(max_length=255, unique=True, blank=True, verbose_name="Battery Passport ID", help_text="Unique identifier for the battery passport (Art. 77(3)) — auto-generated on save if left blank; this is the value encoded in the battery's QR label")
    battery_identification_code = models.CharField(max_length=255, blank=True, null=True, verbose_name="Battery Identification", help_text="Model identification and batch/serial/product number")
    responsible_economic_operator_id = models.CharField(max_length=255, blank=True, null=True, verbose_name="Responsible Economic Operator ID")
    manufacturing_place = models.CharField(max_length=255, blank=True, null=True, verbose_name="Manufacturing Place")
    battery_category = models.CharField(
        max_length=30,
        blank=True,
        null=True,
        choices=[
            ("LMT", "LMT Battery"),
            ("EV", "Electric Vehicle Battery"),
            ("INDUSTRIAL", "Industrial Battery"),
            ("STATIONARY_BESS", "Stationary Battery Energy Storage System"),
        ],
        verbose_name="Battery Category"
    )
    battery_weight_kg = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Battery Weight (kg)")

    # -- Compliance, labels & certifications ------------------------------------
    eu_declaration_of_conformity = models.TextField(blank=True, null=True, verbose_name="EU Declaration of Conformity")
    eu_declaration_of_conformity_id = models.CharField(max_length=255, blank=True, null=True, verbose_name="EU Declaration of Conformity ID")
    test_reports_results = models.TextField(blank=True, null=True, verbose_name="Test Reports Results")
    separate_collection_symbol = models.TextField(blank=True, null=True, verbose_name="Separate Collection Symbol")
    labels_symbols_meaning = models.TextField(blank=True, null=True, verbose_name="Meaning of Labels and Symbols")
    cadmium_lead_symbol = models.TextField(blank=True, null=True, verbose_name="Cadmium and Lead Symbols")

    # -- Battery materials and composition --------------------------------------
    critical_raw_materials = models.TextField(blank=True, null=True, verbose_name="Critical Raw Materials")
    component_materials_name = models.JSONField(default=list, blank=True, verbose_name="Cathode/Anode/Electrolyte Material Names")
    component_materials_cas_number = models.JSONField(default=list, blank=True, verbose_name="Cathode/Anode/Electrolyte Material CAS Numbers")
    component_materials_composition_percent = models.JSONField(default=list, blank=True, verbose_name="Cathode/Anode/Electrolyte Material Composition (%)")
    hazardous_substances_name = models.JSONField(default=list, blank=True, verbose_name="Hazardous Substances — Names")
    hazardous_substances_hazard_class = models.JSONField(default=list, blank=True, verbose_name="Hazardous Substances — Hazard Classes")
    hazardous_substances_identifiers = models.JSONField(default=list, blank=True, verbose_name="Hazardous Substances — CAS/CLP Identifiers")
    hazardous_substances_location = models.JSONField(default=list, blank=True, verbose_name="Hazardous Substances — Location")
    hazardous_substances_concentration_range = models.JSONField(default=list, blank=True, verbose_name="Hazardous Substances — Concentration Range (%)")
    substances_impact_statement = models.TextField(blank=True, null=True, verbose_name="Impact of Substances (Environment/Health/Safety)")

    # -- Carbon footprint ---------------------------------------------------------
    carbon_footprint_kg_per_kwh = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True, verbose_name="Battery Carbon Footprint (kg CO2e/kWh)")
    carbon_footprint_share_raw_material = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Carbon Footprint Share — Raw Material Acquisition (%)")
    carbon_footprint_share_manufacturing = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Carbon Footprint Share — Manufacturing (%)")
    carbon_footprint_share_distribution = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Carbon Footprint Share — Distribution (%)")
    carbon_footprint_share_end_of_life = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Carbon Footprint Share — End of Life/Recycling (%)")
    carbon_footprint_performance_class = models.CharField(max_length=10, blank=True, null=True, verbose_name="Carbon Footprint Performance Class")
    carbon_footprint_study_link = models.TextField(blank=True, null=True, verbose_name="Carbon Footprint Study Link")

    # -- Supply chain due diligence ------------------------------------------------
    due_diligence_report_info = models.TextField(blank=True, null=True, verbose_name="Due Diligence Report Information")
    third_party_supply_chain_assurances = models.TextField(blank=True, null=True, verbose_name="Third Party Supply Chain Assurances")
    eu_taxonomy_disclosure_statement = models.TextField(blank=True, null=True, verbose_name="EU Taxonomy Disclosure Statement")
    sustainability_report = models.TextField(blank=True, null=True, verbose_name="Sustainability Report")

    # -- Circularity and resource efficiency ----------------------------------------
    removal_manual = models.TextField(blank=True, null=True, verbose_name="Manual for Removal from Appliance")
    disassembly_dismantling_manual = models.TextField(blank=True, null=True, verbose_name="Manual for Disassembly/Dismantling")
    spare_parts_supplier_address = models.CharField(max_length=255, blank=True, null=True, verbose_name="Spare Parts Supplier — Postal Address")
    spare_parts_supplier_email = models.CharField(max_length=255, blank=True, null=True, verbose_name="Spare Parts Supplier — Email")
    spare_parts_supplier_web = models.TextField(blank=True, null=True, verbose_name="Spare Parts Supplier — Web Address")
    component_part_numbers = models.TextField(blank=True, null=True, verbose_name="Part Numbers for Components")
    extinguishing_agent = models.CharField(max_length=50, blank=True, null=True, verbose_name="Extinguishing Agent")
    safety_measures_instructions = models.TextField(blank=True, null=True, verbose_name="Safety Measures/Instructions")
    recycled_nickel_preconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Nickel — Pre-consumer (%)")
    recycled_cobalt_preconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Cobalt — Pre-consumer (%)")
    recycled_lithium_preconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Lithium — Pre-consumer (%)")
    recycled_lead_preconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Lead — Pre-consumer (%)")
    recycled_nickel_postconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Nickel — Post-consumer (%)")
    recycled_cobalt_postconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Cobalt — Post-consumer (%)")
    recycled_lithium_postconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Lithium — Post-consumer (%)")
    recycled_lead_postconsumer_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Recycled Lead — Post-consumer (%)")
    renewable_content_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Renewable Content Share (%)")
    eol_role_waste_prevention = models.TextField(blank=True, null=True, verbose_name="End-of-Life — Role in Waste Prevention")
    eol_role_separate_collection = models.TextField(blank=True, null=True, verbose_name="End-of-Life — Role in Separate Collection")
    eol_collection_takeback_info = models.TextField(blank=True, null=True, verbose_name="End-of-Life — Collection/Take-back/Recycling Info")

    # -- Performance and durability --------------------------------------------------
    certified_usable_battery_energy_kwh = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Certified Usable Battery Energy (kWh)")
    initial_self_discharge_rate_percent_per_month = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True, verbose_name="Initial Self-discharge Rate (%/month)")
    rated_capacity_ah = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Rated Capacity (Ah)", help_text="Distinct from nominal_capacity_ah if the passport's reference-condition test differs")
    minimum_voltage_v = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Minimum Voltage (V)")
    maximum_voltage_v = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Maximum Voltage (V)")
    original_power_capability_w = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Original Power Capability (W)")
    max_permitted_battery_power_w = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Maximum Permitted Battery Power (W)")
    power_to_energy_ratio_percent = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, verbose_name="Nominal Power/Energy Ratio (%)")
    initial_round_trip_efficiency_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Initial Round Trip Energy Efficiency (%)")
    round_trip_efficiency_at_50pct_cycle_life_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Round Trip Efficiency at 50% Cycle Life (%)")
    initial_internal_resistance_cell_ohm = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True, verbose_name="Initial Internal Resistance — Cell (Ohm)")
    initial_internal_resistance_pack_ohm = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True, verbose_name="Initial Internal Resistance — Pack (Ohm)")
    initial_internal_resistance_module_ohm = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True, verbose_name="Initial Internal Resistance — Module (Ohm)")
    expected_cycle_life = models.PositiveIntegerField(null=True, blank=True, verbose_name="Expected Lifetime (Charge-discharge Cycles)")
    cycle_life_reference_test = models.CharField(max_length=255, blank=True, null=True, verbose_name="Cycle-life Reference Test")
    cycle_life_test_c_rate = models.DecimalField(max_digits=8, decimal_places=3, null=True, blank=True, verbose_name="C-rate of Cycle-life Test (A/Ah)")
    capacity_threshold_for_exhaustion_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Capacity Threshold for Exhaustion (%)")
    soce_threshold_for_exhaustion_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="SOCE Threshold for Exhaustion (%)")
    warranty_period_years = models.PositiveIntegerField(null=True, blank=True, verbose_name="Warranty Period (Years)")
    date_put_into_service = models.DateField(null=True, blank=True, verbose_name="Date Put Into Service")
    temp_range_idle_lower_c = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Idle Temperature Range — Lower Bound (°C)")
    temp_range_idle_upper_c = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True, verbose_name="Idle Temperature Range — Upper Bound (°C)")

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")
    
    class Meta:
        db_table = 'battery_master'
        verbose_name = 'Battery Master'
        verbose_name_plural = 'Battery Masters'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['registration_number']),
            models.Index(fields=['chassis_no']),
            models.Index(fields=['depot']),
        ]
    
    def __str__(self):
        return f"{self.registration_number} - {self.model or 'Unknown Model'}"

    def save(self, *args, **kwargs):
        # battery_passport_id is the QR-scannable passport identity (unique,
        # non-blank). Auto-generate it here — not just at the API layer — so
        # every creation path (Ninja API, Django admin, plain ORM/migrations)
        # ends up with one, without duplicating this logic at each call site.
        if not self.battery_passport_id:
            self.battery_passport_id = str(uuid.uuid4())
        super().save(*args, **kwargs)
