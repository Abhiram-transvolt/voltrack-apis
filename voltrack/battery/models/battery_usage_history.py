from django.db import models

from .battery_master import BatteryMaster


class BatteryUsageHistory(models.Model):
    """
    Daily usage/health snapshot for a battery recorded in BatteryMaster.
    """
    battery = models.ForeignKey(
        BatteryMaster,
        on_delete=models.CASCADE,
        related_name="usage_history",
        verbose_name="Battery"
    )
    date = models.DateField(
        db_index=True,
        verbose_name="Date"
    )
    distance_km = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        verbose_name="Distance (km)"
    )
    energy_charged_kwh = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        default=0,
        verbose_name="Energy Charged (kWh)"
    )
    energy_discharged_kwh = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        default=0,
        verbose_name="Energy Discharged (kWh)"
    )
    cycle_count = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=0,
        verbose_name="Cycle Count"
    )
    soh_percent = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="SOH (%)"
    )
    capacity_kwh = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        verbose_name="Capacity (kWh)"
    )
    max_temperature = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Max Temperature"
    )
    min_temperature = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Min Temperature"
    )
    thermal_event_count = models.PositiveIntegerField(
        default=0,
        verbose_name="Thermal Event Count"
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Created At")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Updated At")

    class Meta:
        db_table = 'battery_usage_history'
        verbose_name = 'Battery Usage History'
        verbose_name_plural = 'Battery Usage Histories'
        ordering = ['-date']
        constraints = [
            models.UniqueConstraint(
                fields=['battery', 'date'],
                name='unique_battery_usage_per_day'
            )
        ]

    def __str__(self):
        return f"{self.battery.registration_number} - {self.date}"
