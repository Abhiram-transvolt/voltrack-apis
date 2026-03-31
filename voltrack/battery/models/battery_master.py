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
