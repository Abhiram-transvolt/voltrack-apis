from django.db import models


class TopWorstPerformer(models.Model):
    """
    Top and Worst Performer model to track vehicle battery performance rankings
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
    soc_event_count = models.IntegerField(
        default=0,
        verbose_name="SOC Event Count",
        help_text="Number of state of charge events"
    )

    total_events = models.IntegerField(
        default=0,
        verbose_name="Total Events",
        help_text="Total count of all events"
    )
    rank_within_spv = models.IntegerField(
        verbose_name="Rank Within SPV",
        help_text="Performance rank within the SPV region"
    )

    PERFORMANCE_TYPE_CHOICES = [
        ("top", "Top Performer"),
        ("worst", "Worst Performer"),
    ]
    performance_type = models.CharField(
        max_length=10,
        choices=PERFORMANCE_TYPE_CHOICES,
        db_index=True,
        verbose_name="Performance Type",
        help_text="Distinguish between top and worst performers"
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
        db_table = 'top_worst_performer'
        verbose_name = 'Top/Worst Performer'
        verbose_name_plural = 'Top/Worst Performers'
        ordering = ['spv', 'performance_type', 'rank_within_spv']
        indexes = [
            models.Index(fields=['registration_number']),
            models.Index(fields=['vendor']),
            models.Index(fields=['spv']),
            models.Index(fields=['performance_type']),
            models.Index(fields=['spv', 'performance_type', 'rank_within_spv']),
        ]
        unique_together = [
            ('registration_number', 'performance_type', 'spv'),
        ]

    def __str__(self):
        return f"{self.registration_number} - {self.get_performance_type_display()} (Rank: {self.rank_within_spv})"