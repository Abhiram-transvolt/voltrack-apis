from django.db import models


class SOCEvent(models.Model):
    registration_number = models.CharField(max_length=50)

    # Type of event
    EVENT_TYPE_CHOICES = [
        ("jump", "Jump"),
        ("drop", "Drop"),
    ]
    event_type = models.CharField(max_length=10, choices=EVENT_TYPE_CHOICES)

    # SOC values
    soc_before = models.FloatField(null=True, blank=True)
    soc_after = models.FloatField(null=True, blank=True)
    soc_change = models.FloatField(null=True, blank=True)

    # Rate
    rate_per_minute = models.FloatField(null=True, blank=True)

    # Time fields
    time_before = models.DurationField(null=True, blank=True)
    time_after = models.DurationField(null=True, blank=True)

    # GPS timestamps (epoch)
    gps_time_before = models.BigIntegerField(null=True, blank=True)
    gps_time_after = models.BigIntegerField(null=True, blank=True)

    # Delta
    time_delta_seconds = models.IntegerField(null=True, blank=True)

    # Charging status
    charging_status = models.CharField(max_length=50, null=True, blank=True)

    # Source
    source = models.CharField(max_length=100, null=True, blank=True)

    # Meta
    vendor = models.CharField(max_length=100)
    spv = models.CharField(max_length=100)

    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        # Auto-calculate SOC change if not provided
        if self.soc_before is not None and self.soc_after is not None:
            self.soc_change = self.soc_after - self.soc_before

        # Auto-calculate time delta if GPS timestamps available
        if self.gps_time_before and self.gps_time_after:
            self.time_delta_seconds = self.gps_time_after - self.gps_time_before

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.registration_number} - {self.event_type} ({self.soc_change})"