from import_export import resources, fields
from import_export.widgets import ForeignKeyWidget, Widget
from decimal import Decimal, InvalidOperation
from .models import ModelType, Vendor, ModelImage, ModelSpecification, Vehicle


class CleanCharWidget(Widget):
    """Custom widget to handle empty/invalid char values gracefully"""
    
    def clean(self, value, row=None, *args, **kwargs):
        if not value or value in ('', None, 'None', 'null', 'NULL', 'N/A', '-'):
            return None
        return str(value).strip()

    def render(self, value, obj=None, **kwargs):
        return value or ''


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
    model_type = fields.Field(
        column_name="model_type",
        attribute="model_type",
        widget=ForeignKeyWidget(ModelType, "model_number"),
    )

    class Meta:
        model = ModelSpecification
        import_id_fields = ["model_type"]
        fields = ("model_type", "specs")


class ModelImageResource(resources.ModelResource):
    model_type = fields.Field(
        column_name="model_type",
        attribute="model_type",
        widget=ForeignKeyWidget(ModelType, "model_number"),
    )

    class Meta:
        model = ModelImage
        import_id_fields = ["id"]
        fields = ("model_type", "image", "uploaded_at")


class VehicleResource(resources.ModelResource):

    length = fields.Field(
        column_name="length",
        attribute="length",
        widget=CleanCharWidget(),
    )
   

    class Meta:
        model = Vehicle
        import_id_fields = ["registration_number"]
        fields = (
            "registration_number",
            "project_name",
            "company_name",
            "location",
            "depot",
            "chassis_number",
            "motor_no",
            "mac_id",
            "model",
            "vehicle_type",
            "vehicle_category",
            "seating_capacity",
            "length",
            "vehicle_registration_date",
            "battery_type",
            "battery_capacity",
            "updated_date",
        )
