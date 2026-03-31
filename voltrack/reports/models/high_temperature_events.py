from django.db import models


class HighTemperatureEvent(models.Model):
    """
    High Temperature Event model to track vehicle battery high temperature incidents
    """
    registration_number = models.CharField(
        max_length=50,
        db_index=True,
        verbose_name="Registration Number",
        help_text="Vehicle registration number"
    )

    # Overall temperature (in Celsius)
    max_temperature = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Max Temperature (°C)",
        help_text="Overall maximum temperature recorded"
    )
    min_temperature = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Min Temperature (°C)",
        help_text="Overall minimum temperature recorded"
    )

    # Pack-wise max temperature
    max_temp_pack_a = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Max Temp Pack A (°C)",
        help_text="Maximum temperature for Battery Pack A"
    )
    max_temp_pack_b = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Max Temp Pack B (°C)",
        help_text="Maximum temperature for Battery Pack B"
    )
    max_temp_pack_c = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Max Temp Pack C (°C)",
        help_text="Maximum temperature for Battery Pack C"
    )

    # Pack-wise min temperature
    min_temp_pack_a = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Min Temp Pack A (°C)",
        help_text="Minimum temperature for Battery Pack A"
    )
    min_temp_pack_b = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Min Temp Pack B (°C)",
        help_text="Minimum temperature for Battery Pack B"
    )
    min_temp_pack_c = models.FloatField(
        null=True,
        blank=True,
        verbose_name="Min Temp Pack C (°C)",
        help_text="Minimum temperature for Battery Pack C"
    )

    # Time fields (supports datetime formats like "2/1/2026 18:35")
    max_temp_time = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Max Temperature Time",
        help_text="Timestamp when maximum temperature was recorded"
    )
    max_temp_time_pack_a = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Max Temp Time Pack A",
        help_text="Timestamp when pack A maximum temperature was recorded"
    )
    max_temp_time_pack_b = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Max Temp Time Pack B",
        help_text="Timestamp when pack B maximum temperature was recorded"
    )
    max_temp_time_pack_c = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Max Temp Time Pack C",
        help_text="Timestamp when pack C maximum temperature was recorded"
    )

    # Status
    STATUS_CHOICES = [
        ("NORMAL", "Normal"),
        ("WARNING", "Warning"),
        ("SEVERE", "Severe"),
    ]
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        db_index=True,
        verbose_name="Status",
        help_text="Temperature event severity status"
    )

    # Metrics
    high_temp_readings_count = models.IntegerField(
        default=0,
        verbose_name="High Temp Readings Count",
        help_text="Total count of high temperature readings"
    )
    high_temp_duration = models.DurationField(
        null=True,
        blank=True,
        verbose_name="High Temperature Duration",
        help_text="Total duration of high temperature event (format: HH:MM:SS)"
    )

    # Meta info
    vendor = models.CharField(
        max_length=100,
        db_index=True,
        verbose_name="Vendor",
        help_text="Vendor name"
    )
    spv = models.CharField(
        max_length=100,
        db_index=True,
        verbose_name="SPV",
        help_text="Service Partner Vehicle region/location"
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name="Created At"
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Updated At"
    )

    class Meta:
        db_table = 'high_temperature_event'
        verbose_name = 'High Temperature Event'
        verbose_name_plural = 'High Temperature Events'
        ordering = ['-max_temp_time', '-created_at']
        indexes = [
            models.Index(fields=['registration_number']),
            models.Index(fields=['vendor']),
            models.Index(fields=['spv']),
            models.Index(fields=['status']),
            models.Index(fields=['max_temp_time']),
            models.Index(fields=['created_at']),
            models.Index(fields=['spv', 'status']),
        ]

    def __str__(self):
        return f"{self.registration_number} - {self.get_status_display()} ({self.max_temperature}°C)"