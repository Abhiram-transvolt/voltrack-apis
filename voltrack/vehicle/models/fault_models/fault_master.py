from django.db import models


class FaultMaster(models.Model):
    code = models.CharField(
        max_length=100,
        primary_key=True,
        help_text="Unique fault code"
    )

    vendor = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        db_index=True
    )

    fault_name = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    description = models.TextField(
        blank=True,
        null=True
    )

    system = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    subsystem = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    mid = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name="MID"
    )

    severity = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    priority = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    action = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "fault_master"
        verbose_name = "Fault Master"
        verbose_name_plural = "Fault Masters"
        ordering = ["vendor", "code"]

        indexes = [
            models.Index(fields=["vendor"]),
            models.Index(fields=["system"]),
            models.Index(fields=["severity"]),
            models.Index(fields=["priority"]),
        ]

    def __str__(self):
        return f"{self.code} - {self.fault_name or ''}"