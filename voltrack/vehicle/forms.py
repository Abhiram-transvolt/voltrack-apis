from django import forms
from django.forms import ClearableFileInput

from dashboard.models.vehicleTypeMaster.depotMasterList import Depot
from dashboard.models.vehicleTypeMaster.vehicleType import ModelType
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog, BatteryInterventionAttachment


BASE_INPUT_CLASS = (
    "w-full border border-gray-300 rounded px-2 py-1.5 text-sm "
    "focus:outline-none focus:ring-1 focus:ring-blue-500"
)
BASE_SELECT_CLASS = (
    "w-full border border-gray-300 rounded px-2 py-1.5 text-sm "
    "focus:outline-none focus:ring-1 focus:ring-blue-500"
)
BASE_TEXTAREA_CLASS = (
    "w-full border border-gray-300 rounded px-2 py-1.5 text-sm "
    "focus:outline-none focus:ring-1 focus:ring-blue-500"
)
BASE_FILE_CLASS = (
    "block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 "
    "file:rounded file:border-0 file:text-sm file:font-semibold "
    "file:bg-blue-50 file:text-blue-700 hover:file:bg-blue-100"
)


class BatteryInterventionLogForm(forms.ModelForm):

    project_depot = forms.ChoiceField(
        choices=[],
        required=False,
        label="Depot",
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
    )

    # Overridden as a ChoiceField so it renders as a <select> populated from
    # the ModelType master table rather than a free-text input.
    vehicle_model = forms.ChoiceField(
        choices=[],      # populated dynamically in __init__
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
    )

    # Explicitly declare so we can set required=False; the model default 'pending'
    # is used when the user leaves it unchanged.
    effectiveness_check = forms.ChoiceField(
        choices=BatteryInterventionLog.EFFECTIVENESS_CHOICES,
        required=False,
        initial='pending',
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Effectiveness Check",
    )

    def __init__(self, *args, **kwargs):
        project_name = kwargs.pop("project_name", None)
        super().__init__(*args, **kwargs)

        # Build choices from ModelType master data
        model_choices = [('', '— Select Model —')] + [
            (mt.model_number, str(mt))
            for mt in ModelType.objects.select_related('vendor').order_by('model_number')
        ]
        self.fields['vehicle_model'].choices = model_choices

        depot_choices = [('', '-- Select Depot --')]
        if project_name:
            depot_choices += [
                (d.name, d.name)
                for d in Depot.objects.filter(project__name=project_name, is_active=True).order_by('name')
            ]

        instance = kwargs.get('instance')
        if not project_name and instance and instance.project_depot:
            if (instance.project_depot, instance.project_depot) not in depot_choices:
                depot_choices.append((instance.project_depot, instance.project_depot))

        self.fields['project_depot'].choices = depot_choices
        if instance and instance.project_depot:
            self.fields['project_depot'].initial = instance.project_depot

        # When editing an existing record, pre-select the stored value
        if instance and instance.vehicle_model:
            self.fields['vehicle_model'].initial = instance.vehicle_model

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.project_depot = self.cleaned_data.get("project_depot") or ""
        # Ensure effectiveness_check is never blank (model has default='pending')
        if not instance.effectiveness_check:
            instance.effectiveness_check = 'pending'
        if commit:
            instance.save()
        return instance

    class Meta:
        model = BatteryInterventionLog
        fields = [
            "issue_reported_date",
            "vehicle_number",
            "project_depot",
            "vehicle_model",
            "alarm_type",
            "severity",
            "status",
            "issue",
            "cause",
            "rca_category",
            "solution",
            "resolved_by",
            "preventive_measures",
            "observation",
            "downtime_hours",
            "issue_resolved_date",
            "effectiveness_check",
            "remarks",
        ]
        widgets = {
            "issue_reported_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "issue_resolved_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "vehicle_number": forms.TextInput(
    attrs={
        "class": BASE_INPUT_CLASS,
        "data-vehicle-suggester": "true",
        "placeholder":"Registration Number"
    }
),
            # vehicle_model handled by the ChoiceField above
            "alarm_type": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "severity": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "status": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "issue": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "cause": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "rca_category": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "solution": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "observation": forms.Textarea(
                attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}
            ),
            "preventive_measures": forms.Textarea(
                attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}
            ),
            "downtime_hours": forms.NumberInput(
                attrs={"class": BASE_INPUT_CLASS, "step": "0.1"}
            ),
            "resolved_by": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "remarks": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
        }


class BatteryInterventionAttachmentForm(forms.ModelForm):
    class Meta:
        model = BatteryInterventionAttachment
        fields = ['file', 'description']
        widgets = {
            'file': ClearableFileInput(attrs={
                'class': BASE_FILE_CLASS,
                'accept': '.pdf,.doc,.docx,.xls,.xlsx,.jpg,.jpeg,.png,.txt'
            }),
            'description': forms.TextInput(attrs={
                'class': BASE_INPUT_CLASS,
                'placeholder': 'Optional: Brief description of attachment'
            }),
        }
