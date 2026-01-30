from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
import json


class DailyLog(models.Model):
    """
    Daily Log model for tracking vehicle operations and logistics.
    """
    # Primary Information
    log_date = models.DateField(verbose_name="Log Date", db_index=True)
    
    # Driver & Vehicle Information (Manawar to Jhulwania)
    driver_id = models.CharField(max_length=50, verbose_name="Driver ID", blank=True, null=True)
    lr = models.CharField(max_length=100, verbose_name="LR", blank=True, null=True, help_text="Lorry Receipt Number")
    from_location = models.CharField(max_length=255, verbose_name="From", blank=True, null=True)
    trailer_no = models.CharField(max_length=50, verbose_name="Trailer No.", blank=True, null=True)
    horse_no = models.CharField(max_length=50, verbose_name="Horse No.", blank=True, null=True)
    trailer_oem = models.CharField(max_length=100, verbose_name="Trailer OEM", blank=True, null=True)
    delivery_no = models.CharField(max_length=100, verbose_name="Delivery No.", blank=True, null=True)
    tonnage_load = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Tonnage Load", blank=True, null=True, help_text="in tonnes")
    toll_paid_manawar_jhulwania = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Toll Paid (Manawar to Jhulwania)", blank=True, null=True, help_text="in rupees")
    
    # Jhulwania Information
    driver_id_jhulwania = models.CharField(max_length=50, verbose_name="Driver ID (Jhulwania)", blank=True, null=True)
    trailer_no_jhulwania = models.CharField(max_length=50, verbose_name="Trailer No. (Jhulwania)", blank=True, null=True)
    horse_no_jhulwania = models.CharField(max_length=50, verbose_name="Horse No. (Jhulwania)", blank=True, null=True)
    toll_paid_jhulwania_dhule = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Toll Paid (Jhulwania to Dhule)", blank=True, null=True, help_text="in rupees")
    
    # Unload & Maintenance
    tonnage_unload = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Tonnage Unload", blank=True, null=True, help_text="in tonnes")
    maintenance = models.TextField(verbose_name="Maintenance", blank=True, null=True, help_text="Maintenance notes or issues")
    
    # Metadata
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_logs', verbose_name="Created By")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")
    
    class Meta:
        db_table = 'mis_daily_log'
        verbose_name = 'Daily Log'
        verbose_name_plural = 'Daily Logs'
        ordering = ['-log_date', '-created_at']
        indexes = [
            models.Index(fields=['-log_date']),
            models.Index(fields=['horse_no']),
            models.Index(fields=['trailer_no']),
        ]
    
    def __str__(self):
        return f"Log {self.log_date} - {self.horse_no or 'N/A'} - {self.trailer_no or 'N/A'}"
    
    def clean(self):
        """Validate log data"""
        if self.tonnage_load and self.tonnage_unload:
            if self.tonnage_unload > self.tonnage_load:
                raise ValidationError({
                    'tonnage_unload': 'Tonnage unload cannot be greater than tonnage load'
                })


class CalculatedTrip(models.Model):
    """
    Stores calculated trip data from telemetry.
    Can be merged with DailyLog entries for complete reports.
    """
    # Identification
    vehicle_no = models.CharField(max_length=50, verbose_name="Vehicle Number", db_index=True)
    log_date = models.DateField(verbose_name="Trip Date", db_index=True)
    
    # Manawar (Start)
    manawar_in_time = models.DateTimeField(null=True, blank=True, verbose_name="Manawar In Time")
    manawar_out_time = models.DateTimeField(null=True, blank=True, verbose_name="Manawar Out Time")
    start_soc = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Start SOC (%)")
    trip_start_km = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Trip Start KM")
    closing_soc = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Closing SOC After Charging (%)")
    
    # Dhar/Manawar Charging
    dhar_charging_start_date = models.DateField(null=True, blank=True, verbose_name="Dhar Charging Start Date")
    dhar_charging_start_time = models.TimeField(null=True, blank=True, verbose_name="Dhar Charging Start Time")
    dhar_charging_end_time = models.TimeField(null=True, blank=True, verbose_name="Dhar Charging End Time")
    dhar_kwh = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="KWH (Dhar)")
    dhar_charging_duration = models.CharField(max_length=10, null=True, blank=True, verbose_name="Dhar Charging Time (HH:MM)")
    manawar_loading_time = models.CharField(max_length=10, null=True, blank=True, verbose_name="Manawar Loading Time (HH:MM)")
    
    # Manawar to Julwaniya
    manawar_julwaniya_stoppage = models.CharField(max_length=10, null=True, blank=True, verbose_name="Stoppage Manawar-Julwaniya (HH:MM)")
    manawar_julwaniya_moving = models.CharField(max_length=10, null=True, blank=True, verbose_name="Moving Time Manawar-Julwaniya (HH:MM)")
    manawar_julwaniya_total = models.CharField(max_length=10, null=True, blank=True, verbose_name="Total Time Manawar-Julwaniya (HH:MM)")
    
    # Julwaniya
    julwaniya_entry_time = models.DateTimeField(null=True, blank=True, verbose_name="Julwaniya Entry Time")
    julwaniya_exit_time = models.DateTimeField(null=True, blank=True, verbose_name="Julwaniya Exit Time")
    closing_km_julwaniya = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Closing KM Julwaniya")
    end_soc_julwaniya = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="End SOC Julwaniya (%)")
    start_soc_julwaniya = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Start SOC Julwaniya (%)")
    closing_soc_julwaniya = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Closing SOC Julwaniya (%)")
    julwaniya_charging_start_date = models.DateField(null=True, blank=True, verbose_name="Julwaniya Charging Start Date")
    julwaniya_charging_start_time = models.TimeField(null=True, blank=True, verbose_name="Julwaniya Charging Start Time")
    julwaniya_charging_end_time = models.TimeField(null=True, blank=True, verbose_name="Julwaniya Charging End Time")
    julwaniya_kwh = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="KWH Julwaniya")
    julwaniya_charging_duration = models.CharField(max_length=10, null=True, blank=True, verbose_name="Julwaniya Charging Time (HH:MM)")
    idle_time_julwaniya = models.CharField(max_length=10, null=True, blank=True, verbose_name="Idle Time Julwaniya (HH:MM)")
    start_km_after_julwaniya = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Start KM After Julwaniya")
    
    # Julwaniya to Dhule
    julwaniya_dhule_stoppage = models.CharField(max_length=10, null=True, blank=True, verbose_name="Stoppage Julwaniya-Dhule (HH:MM)")
    
    # Dhule
    dhule_entry_time = models.DateTimeField(null=True, blank=True, verbose_name="Dhule Entry Time")
    dhule_exit_time = models.DateTimeField(null=True, blank=True, verbose_name="Dhule Exit Time")
    closing_km_dhule = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Closing KM Dhule")
    end_soc_dhule = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="End SOC Dhule (%)")
    start_soc_dhule = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Start SOC Dhule (%)")
    closing_soc_dhule = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, verbose_name="Closing SOC Dhule (%)")
    dhule_charging_start_date = models.DateField(null=True, blank=True, verbose_name="Dhule Charging Start Date")
    dhule_charging_start_time = models.TimeField(null=True, blank=True, verbose_name="Dhule Charging Start Time")
    dhule_charging_end_time = models.TimeField(null=True, blank=True, verbose_name="Dhule Charging End Time")
    dhule_kwh = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="KWH Dhule")
    dhule_charging_duration = models.CharField(max_length=10, null=True, blank=True, verbose_name="Dhule Charging Time (HH:MM)")
    idle_time_dhule = models.CharField(max_length=10, null=True, blank=True, verbose_name="Idle Time Dhule (HH:MM)")
    
    # Return Journey (Julwaniya-related fields removed)
    dhar_reach_time = models.DateTimeField(null=True, blank=True, verbose_name="Dhar Reach Time")
    trip_closed_km = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Trip Closed KM")
    dhar_reach_date = models.DateField(null=True, blank=True, verbose_name="Dhar Reach Date")
    vehicle_out_time = models.DateTimeField(null=True, blank=True, verbose_name="Vehicle Out Time")
    
    # Totals
    all_station_total_charging_hours = models.CharField(max_length=10, null=True, blank=True, verbose_name="Total Charging Hours (HH:MM)")
    vehicle_total_trip_time = models.CharField(max_length=10, null=True, blank=True, verbose_name="Total Trip Time (HH:MM)")
    total_distance_km = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Total Distance (km)")
    total_kwh = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Total KWH")
    efficiency_kwh_per_km = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Efficiency (kWh/km)")
    total_trip_km = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True, verbose_name="Total Trip KM")
    
    # Metadata
    calculated_at = models.DateTimeField(auto_now_add=True, verbose_name="Calculated At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")
    
    # Store raw calculation data as JSON for debugging
    raw_data = models.TextField(null=True, blank=True, verbose_name="Raw Calculation Data")
    
    class Meta:
        db_table = 'mis_calculated_trip'
        verbose_name = 'Calculated Trip'
        verbose_name_plural = 'Calculated Trips'
        ordering = ['-log_date', '-manawar_in_time']
        indexes = [
            models.Index(fields=['-log_date']),
            models.Index(fields=['vehicle_no']),
            models.Index(fields=['vehicle_no', 'log_date']),
        ]
        unique_together = [['vehicle_no', 'manawar_in_time']]
    
    def __str__(self):
        return f"Trip {self.vehicle_no} - {self.log_date}"
    
    def set_raw_data(self, data_dict):
        """Store raw calculation data as JSON."""
        self.raw_data = json.dumps(data_dict, default=str)
    
    def get_raw_data(self):
        """Retrieve raw calculation data from JSON."""
        if self.raw_data:
            return json.loads(self.raw_data)
        return {}


class RecomputeRun(models.Model):
    """Tracks month-to-date recompute executions for observability and audit."""
    STATUS_CHOICES = (
        ("running", "Running"),
        ("success", "Success"),
        ("failed", "Failed"),
    )

    month = models.DateField(help_text="First day of the month being recomputed")
    target_day = models.DateField(help_text="Target day (typically yesterday)")
    lookback_days = models.IntegerField(default=5)
    vehicle_no = models.CharField(max_length=50, blank=True, null=True, help_text="Optional vehicle filter")

    # Metrics
    raw_rows = models.IntegerField(default=0)
    telemetry_rows = models.IntegerField(default=0)
    calculated_trips = models.IntegerField(default=0)
    deleted_count = models.IntegerField(default=0)
    saved_count = models.IntegerField(default=0)
    duration_seconds = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)

    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="running")
    error_message = models.TextField(blank=True, null=True)

    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        db_table = 'mis_recompute_run'
        indexes = [
            models.Index(fields=['-started_at']),
            models.Index(fields=['month']),
            models.Index(fields=['status']),
        ]
        ordering = ['-started_at']

    def __str__(self):
        m = self.month.strftime('%Y-%m') if self.month else 'N/A'
        return f"Recompute {m} ({self.status})"
