from django.db import models


class BatteryVoltageDifferentialEvent(models.Model):
    registration_number = models.CharField(max_length=50)

    # -------- Pack A --------
    pack_a_max_cell_volt = models.FloatField(null=True, blank=True)
    pack_a_min_cell_volt = models.FloatField(null=True, blank=True)
    pack_a_diff = models.FloatField(null=True, blank=True)
    pack_a_diff_time = models.DateTimeField(null=True, blank=True)

    # -------- Pack B --------
    pack_b_max_cell_volt = models.FloatField(null=True, blank=True)
    pack_b_min_cell_volt = models.FloatField(null=True, blank=True)
    pack_b_diff = models.FloatField(null=True, blank=True)
    pack_b_diff_time = models.DateTimeField(null=True, blank=True)

    # -------- Summary --------
    high_diff_count = models.IntegerField(default=0)

    # -------- Meta --------
    vendor = models.CharField(max_length=100)
    spv = models.CharField(max_length=100)

    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        # Auto-calculate diffs (optional but useful)
        if self.pack_a_max_cell_volt is not None and self.pack_a_min_cell_volt is not None:
            self.pack_a_diff = self.pack_a_max_cell_volt - self.pack_a_min_cell_volt

        if self.pack_b_max_cell_volt is not None and self.pack_b_min_cell_volt is not None:
            self.pack_b_diff = self.pack_b_max_cell_volt - self.pack_b_min_cell_volt

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.registration_number} - Voltage Δ ({self.high_diff_count})"