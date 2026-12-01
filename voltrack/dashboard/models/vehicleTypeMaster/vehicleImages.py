from django.db import models
from django.core.exceptions import ValidationError
from .vehicleType import ModelType


class ModelImage(models.Model):
    model_type = models.ForeignKey(
        ModelType, on_delete=models.CASCADE, related_name="images"
    )
    image = models.ImageField(upload_to="vehicles/")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        """Limit images per vehicle type to 2"""
        # On the admin "add" page the ModelType is not saved yet, so model_type_id is None and
        # the parent cannot have images; the inline formset (max_num / validate_max) limits that
        # case. Query by id so the unsaved parent's related manager is never touched.
        if self.model_type_id is None or self.pk:
            return
        if ModelImage.objects.filter(model_type_id=self.model_type_id).count() >= 2:
            raise ValidationError("A vehicle type can have a maximum of 2 images.")

    def __str__(self):
        return f"Image for {self.model_type.model_number}"

    class Meta:
        verbose_name = "Model image"
        verbose_name_plural = "Model images"
        db_table = (
            "dashboard_vehicleimage"  # Keep old table name to avoid migration issues
        )
