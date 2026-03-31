from django.db import models


class TemperatureDifferentialEvent(models.Model):
    registration_number = models.CharField(max_length=50)

    # -------- Pack A --------
    pack_a_highest_temp = models.FloatField(null=True, blank=True)
    pack_a_lowest_temp = models.FloatField(null=True, blank=True)
    pack_a_diff = models.FloatField(null=True, blank=True)
    pack_a_diff_time = models.DateTimeField(null=True, blank=True)

    # -------- Pack B --------
    pack_b_highest_temp = models.FloatField(null=True, blank=True)
    pack_b_lowest_temp = models.FloatField(null=True, blank=True)
    pack_b_diff = models.FloatField(null=True, blank=True)
    pack_b_diff_time = models.DateTimeField(null=True, blank=True)

    # -------- Pack C --------
    pack_c_highest_temp = models.FloatField(null=True, blank=True)
    pack_c_lowest_temp = models.FloatField(null=True, blank=True)
    pack_c_diff = models.FloatField(null=True, blank=True)
    pack_c_diff_time = models.DateTimeField(null=True, blank=True)

    # -------- Summary --------
    high_diff_count = models.IntegerField(default=0)

    # -------- Meta --------
    vendor = models.CharField(max_length=100)
    spv = models.CharField(max_length=100)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.registration_number} - ΔT Events ({self.high_diff_count})"