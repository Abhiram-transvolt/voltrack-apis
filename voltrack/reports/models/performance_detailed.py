from django.db import models


class PerformanceDetail(models.Model):
    """
    Performance Detail model to track detailed vehicle battery performance metrics
    """
    registration_number = models.CharField(
        max_length=50,
        db_index=True,
        verbose_name="Registration Number",
        help_text="Vehicle registration number"
    )
    vendor = models.CharField(
        max_length=50,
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

    high_temp_count = models.IntegerField(
        default=0,
        verbose_name="High Temperature Count",
        help_text="Number of high temperature events"
    )
    temp_diff_count = models.IntegerField(
        default=0,
        verbose_name="Temperature Differential Count",
        help_text="Number of temperature differential events"
    )
    voltage_diff_count = models.IntegerField(
        default=0,
        verbose_name="Voltage Differential Count",
        help_text="Number of voltage differential events"
    )
    soc_jump_drops_event_count = models.IntegerField(
        default=0,
        verbose_name="SOC Jump/Drops Event Count",
        help_text="Number of state of charge jump/drop events"
    )

    total_events = models.IntegerField(
        default=0,
        verbose_name="Total Events",
        help_text="Total count of all events (auto-calculated)"
    )
    rank_within_spv = models.IntegerField(
        verbose_name="Rank Within SPV",
        help_text="Performance rank within the SPV region"
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Created At"
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Updated At"
    )

    class Meta:
        db_table = 'performance_detail'
        verbose_name = 'Performance Detail'
        verbose_name_plural = 'Performance Details'
        ordering = ['spv', 'rank_within_spv']
        indexes = [
            models.Index(fields=['registration_number']),
            models.Index(fields=['vendor']),
            models.Index(fields=['spv']),
            models.Index(fields=['spv', 'rank_within_spv']),
            models.Index(fields=['created_at']),
        ]
        unique_together = [
            ('registration_number', 'spv'),
        ]

    def save(self, *args, **kwargs):
        # Auto-calculate total events
        self.total_events = (
            self.high_temp_count +
            self.temp_diff_count +
            self.voltage_diff_count +
            self.soc_jump_drops_event_count
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.registration_number} - {self.spv} (Rank: {self.rank_within_spv})"