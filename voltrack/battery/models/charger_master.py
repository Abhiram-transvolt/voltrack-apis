from django.db import models


class ChargerMaster(models.Model):
    project_name = models.CharField(max_length=255)

    charger_oem = models.CharField(max_length=255, null=True, blank=True)
    billing_entity = models.CharField(max_length=255, null=True, blank=True)

    charger_serial_number = models.CharField(
        max_length=255,
        null=True,
        blank=True,
    )

    charger_capacity = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True
    )

    charger_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True
    )

    date_of_purchase = models.DateField(null=True, blank=True)

    warranty_start_date = models.DateField(null=True, blank=True)
    warranty_term = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Warranty duration in years"
    )
    warranty_end_date = models.DateField(null=True, blank=True)

    amc_status = models.CharField(max_length=100, null=True, blank=True)

    amc_cost = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True
    )

    amc_tenure_years = models.PositiveIntegerField(
        null=True,
        blank=True
    )

    amc_start_date = models.DateField(null=True, blank=True)
    amc_end_date = models.DateField(null=True, blank=True)

    insurance_status = models.CharField(max_length=100, null=True, blank=True)

    insurance_tenure_years = models.PositiveIntegerField(
        null=True,
        blank=True
    )

    insurance_start_date = models.DateField(null=True, blank=True)
    insurance_end_date = models.DateField(null=True, blank=True)

    remarks = models.TextField(null=True, blank=True)

    depot = models.CharField(max_length=255, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Charger Master"
        verbose_name_plural = "Charger Masters"

    def __str__(self):
        return (
            f"{self.project_name} - "
            f"{self.charger_serial_number or 'No Serial Number'}"
        )