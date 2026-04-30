from import_export import resources
from .models import ModelType, Vendor, ModelImage, ModelSpecification, Vehicle


class VendorResource(resources.ModelResource):
    class Meta:
        model = Vendor
        import_id_fields = ["vendor_name"]
        fields = (
            "vendor_name",
            "vendor_support_email",
            "transvolt_contact_email",
            "vendor_support_site",
            "details",
        )


class ModelTypeResource(resources.ModelResource):
    class Meta:
        model = ModelType
        import_id_fields = ["model_number"]
        fields = ("vendor", "model_number", "category", "created_at")


class ModelSpecificationResource(resources.ModelResource):
    class Meta:
        model = ModelSpecification
        import_id_fields = ["vehicle_type"]
        fields = ("vehicle_type", "specs")


class ModelImageResource(resources.ModelResource):
    class Meta:
        model = ModelImage
        import_id_fields = ["id"]
        fields = ("vehicle_type", "image", "uploaded_at")


class VehicleResource(resources.ModelResource):
    class Meta:
        model = Vehicle
        import_id_fields = ["registration_number"]
        fields = (
            "registration_number",
            "model",
            "length",
            "vehicle_category",
            "depot",
            "battery_type",
            "battery_capacity",
            "odometer_reading",
            "state_of_health",
            "updated_date",
        )
