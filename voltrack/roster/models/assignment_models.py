from django.db import models
from django.core.exceptions import ValidationError
from .transport_model import TransportMaster
from .driver_model import DriverMaster
import re


class HorseTrolleyAssignment(models.Model):
    horse_number = models.CharField(max_length=50, db_index=True)
    trolley_number = models.CharField(
        max_length=50, blank=True, null=True, db_index=True
    )
    driver_code = models.CharField(max_length=50, db_index=True)
    driver_name = models.CharField(max_length=200)
    assigned_date = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    class Meta:
        db_table = "horse_trolley_assignment"
        verbose_name = "Horse Trolley Assignment"
        verbose_name_plural = "Horse Trolley Assignments"
        ordering = ["-assigned_date"]

    def clean(self):
        if not TransportMaster.objects.filter(horse_number=self.horse_number).exists():
            raise ValidationError(
                {"horse_number": "Horse number does not exist in Transport Master."}
            )

        if self.trolley_number:
            if not TransportMaster.objects.filter(
                trolley_number=self.trolley_number
            ).exists():
                raise ValidationError(
                    {
                        "trolley_number": "Trolley number does not exist in Transport Master."
                    }
                )

        if not DriverMaster.objects.filter(
            employee_code=self.driver_code, is_active=True
        ).exists():
            raise ValidationError(
                {"driver_code": "Driver code does not exist or driver is inactive."}
            )

        if self.driver_name:
            self.driver_name = self.driver_name.strip().title()

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.horse_number} - {self.driver_name}"
