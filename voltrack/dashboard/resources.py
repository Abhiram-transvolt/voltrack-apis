from import_export import resources, fields
from import_export.widgets import ForeignKeyWidget
from .models import ModelType, Vendor, ModelImage, ModelSpecification, Vehicle


class VendorResource(resources.ModelResource):
    class Meta:
        model = Vendor
        import_id_fields = ["vendor_name"]
        fields = (
            "vendor_name",
            "vendor_support_email",
            "transvolt_contact_email",
            "transvolt_contact_person_mobile_no",
            "vendor_support_site",
            "details",
        )


class ModelTypeResource(resources.ModelResource):
    vendor = fields.Field(
        column_name="vendor",
        attribute="vendor",
        widget=ForeignKeyWidget(Vendor, "vendor_name"),
    )

    class Meta:
        model = ModelType
        import_id_fields = ["model_number"]
        fields = ("vendor", "model_number", "category", "created_at")


class ModelSpecificationResource(resources.ModelResource):
    vehicle_type = fields.Field(
        column_name="vehicle_type",
        attribute="vehicle_type",
        widget=ForeignKeyWidget(ModelType, "model_number"),
    )

    class Meta:
        model = ModelSpecification
        import_id_fields = ["vehicle_type"]
        fields = ("vehicle_type", "specs")


class ModelImageResource(resources.ModelResource):
    vehicle_type = fields.Field(
        column_name="vehicle_type",
        attribute="vehicle_type",
        widget=ForeignKeyWidget(ModelType, "model_number"),
    )

    class Meta:
        model = ModelImage
        import_id_fields = ["id"]
        fields = ("vehicle_type", "image", "uploaded_at")


class VehicleResource(resources.ModelResource):
    model = fields.Field(
        column_name="model",
        attribute="model",
        widget=ForeignKeyWidget(ModelType, "model_number"),
    )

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
