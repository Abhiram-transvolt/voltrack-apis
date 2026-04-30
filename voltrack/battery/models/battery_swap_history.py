from django.db import models


class BatterySwapHistory(models.Model):
    """
    Model to track battery swap history including fitment details and vehicle information.
    """
    date_of_received = models.DateField(null=True, blank=True, verbose_name="Date of Received")
    part_no = models.CharField(max_length=100, verbose_name="Part No.")
    new_serial_number = models.CharField(max_length=100, verbose_name="New Serial Number")
    old_serial_number = models.CharField(max_length=100, verbose_name="Old Serial Number")
    supplier_name = models.CharField(max_length=200, verbose_name="Supplier Name")
    date_of_battery_fitment = models.DateField(verbose_name="Date of Battery Fitment")
    vehicle_no = models.CharField(max_length=50, verbose_name="Vehicle No.")
    kms = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Kilometers")
    pack_no = models.CharField(max_length=50, verbose_name="Pack No.")
    bus_model = models.CharField(max_length=50, verbose_name="Bus Model")
    location = models.CharField(max_length=200, verbose_name="Location")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'battery_swap_history'
        verbose_name = 'Battery Swap History'
        verbose_name_plural = 'Battery Swap Histories'
        ordering = ['-date_of_battery_fitment']

    def __str__(self):
        return f"{self.vehicle_no} - {self.new_serial_number} ({self.date_of_battery_fitment})"
