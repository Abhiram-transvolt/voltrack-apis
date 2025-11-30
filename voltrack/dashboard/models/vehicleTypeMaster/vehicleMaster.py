from django.db import models
from .vehicleType import ModelType


class Vehicle(models.Model):
    registration_number = models.CharField(max_length=50, unique=True)
    # renamed from `vehicle_type` to `model` per request
    model = models.ForeignKey(
        ModelType, on_delete=models.CASCADE, related_name="vehicles"
    )
    # chassis_number = models.CharField(max_length=100, blank=True, null=True)
    # motor_number = models.CharField(max_length=100, blank=True, null=True)

    length = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    vehicle_category = models.CharField(max_length=50, blank=True, null=True)
    depot = models.CharField(max_length=255, blank=True, null=True)

    battery_type = models.CharField(max_length=255, blank=True, null=True)
    battery_capacity = models.CharField(max_length=50, blank=True, null=True)

    odometer_reading = models.PositiveIntegerField(blank=True, null=True)
    state_of_health = models.CharField(max_length=50, blank=True, null=True)
    updated_date = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.registration_number
