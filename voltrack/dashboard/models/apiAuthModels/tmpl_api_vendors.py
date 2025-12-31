from django.db import models
from .tmpl_api_auth import ApiAuth


class ApiVendor(models.Model):
    """
    Model to store API vendor permissions.
    Database table for FastAPI application to manage vendor access control.
    """
    api_auth = models.ForeignKey(
        ApiAuth,
        on_delete=models.CASCADE,
        related_name="vendors",
        help_text="The API authentication credential for this vendor"
    )
    vendor_name = models.CharField(max_length=255, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "API Vendor"
        verbose_name_plural = "API Vendors"
        db_table = "tmpl_api_vendors"
        ordering = ["-created_at"]
        unique_together = [["api_auth", "vendor_name"]]

    def __str__(self):
        return f"{self.vendor_name} - {self.api_auth.username}"
