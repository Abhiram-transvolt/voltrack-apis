from django import forms
from django.forms import ClearableFileInput
from django.db.models import Q
from dashboard.models.vehicleTypeMaster.depotMasterList import Depot
from dashboard.models.vehicleTypeMaster.vehicleType import ModelType
from vehicle.alarm_types import ALARM_TYPE_CHOICES, normalise_alarm
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog, BatteryInterventionAttachment
from vehicle.models.resolver_name import ResolverName
from vehicle.service.intervention_teams import clean_team
from vehicle.models.risk_assesment import RiskAssessment
from vehicle.models.capa_action import CAPAAction
from vehicle.models.lesson_learned import LessonsLearned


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

def _get_resolver_choices(project_name=None, current_value=None):
    """
    Build a project-aware choices list for the resolved_by dropdown.

    Order:
      1. Blank / prompt option
      2. Active resolvers scoped to the active project
      3. Active resolvers with no project set (global)
      4. Current value (if editing and missing)
      5. '✚ Add new resolver…' sentinel
    """
    # One query: the active resolvers for this project plus the global ones, split here.
    active = ResolverName.objects.filter(is_active=True)
    if project_name:
        rows = list(
            active.filter(Q(project__iexact=project_name) | Q(project__isnull=True) | Q(project=''))
            .order_by('name')
        )
        in_project = [r for r in rows if (r.project or '').lower() == project_name.lower()]
        curated_rows = in_project + [r for r in rows if r not in in_project]   # project first, then global
    else:
        curated_rows = list(active.order_by('name'))

    choices = [('', '— Select Resolver —')]

    for row in curated_rows:
        label = row.name
        if row.designation:
            label = f'{row.name} ({row.designation})'
        if row.kind == ResolverName.KIND_EXTERNAL:
            label += ' - External'
        choices.append((row.name, label))

    # If editing and the stored value is somehow missing, add it
    all_values = {value for value, _ in choices}
    if current_value and current_value not in all_values:
        choices.append((current_value, current_value))

    # Sentinel for "add new"
    choices.append(('__other__', '✚ Add new resolver…'))

    return choices

def model_type_choices():
    """Vehicle model dropdown choices."""
    return [('', '— Select Model —')] + [
        (mt.model_number, str(mt))
        for mt in ModelType.objects.select_related('vendor').order_by('model_number')
    ]


def depot_choices_for(project_name):
    """Depot dropdown choices for a project."""
    choices = [('', '-- Select Depot --')]
    if project_name:
        choices += [
            (d.name, d.name)
            for d in Depot.objects.filter(project__name=project_name, is_active=True).order_by('name')
        ]
    return choices


def with_current_resolver(choices, current_value):
    """Add a stored resolver missing from the list, just before the "add new" entry."""
    if not current_value or current_value in {value for value, _ in choices}:
        return list(choices)
    choices = list(choices)
    insert_at = len(choices) - 1 if choices and choices[-1][0] == '__other__' else len(choices)
    choices.insert(insert_at, (current_value, current_value))
    return choices


RCA_METHODOLOGY_CHOICES = [
    ('', '— Select Methodology —'),
    ('5_why', '5-Why'),
    ('fishbone', 'Fishbone / Ishikawa'),
    ('fault_tree', 'Fault Tree Analysis'),
    ('fmea', 'FMEA'),
    ('8d', '8D'),
    ('bow_tie', 'Bow-Tie Analysis'),
    ('pareto', 'Pareto Analysis'),
    ('drill_down', 'Drill-Down'),
]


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

    rca_methodology = forms.ChoiceField(
        choices=RCA_METHODOLOGY_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="RCA Methodology",
    )

    def __init__(self, *args, **kwargs):
        project_name = kwargs.pop("project_name", None)
        super().__init__(*args, **kwargs)

        instance = kwargs.get('instance')
        if instance and instance.rca_methodology:
            existing = {v for v, _ in RCA_METHODOLOGY_CHOICES}
            if instance.rca_methodology not in existing:
                self.fields['rca_methodology'].choices = (
                    list(self.fields['rca_methodology'].choices)
                    + [(instance.rca_methodology, instance.rca_methodology)]
                )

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

        if not project_name and instance and instance.project_depot:
            if (instance.project_depot, instance.project_depot) not in depot_choices:
                depot_choices.append((instance.project_depot, instance.project_depot))

        self.fields['project_depot'].choices = depot_choices
        if instance and instance.project_depot:
            self.fields['project_depot'].initial = instance.project_depot

        # When editing an existing record, pre-select the stored value
        if instance and instance.vehicle_model:
            self.fields['vehicle_model'].initial = instance.vehicle_model

        # Dynamic resolved_by dropdown — scoped to active project
        current_val = (instance.resolved_by or '') if instance and instance.pk else ''
        self.fields['resolved_by'] = forms.ChoiceField(
            choices=_get_resolver_choices(project_name=project_name, current_value=current_val),
            required=False,
            label="Resolved By",
            widget=forms.Select(attrs={
                "class": BASE_SELECT_CLASS,
                "data-resolver-select": "true",
            }),
        )


    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.project_depot = self.cleaned_data.get("project_depot") or ""
        # Handle __other__ sentinel — the view adds the new name; here we clear the sentinel
        resolved_by = self.cleaned_data.get("resolved_by", "")
        if resolved_by == "__other__":
            resolved_by = ""
        instance.resolved_by = resolved_by
        # Ensure effectiveness_check is never blank (model has default='pending')
        if not instance.effectiveness_check:
            instance.effectiveness_check = "pending"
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
            "battery_pack_id_serial_number",
            "asset_tag",
            "affected_quantity",
            "fault_code",
            "target_closure_date",
            "owner",
            "reinspection_date",
            "issue",
            "cause",
            "rca_methodology",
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
                    "placeholder": "Registration Number",
                }
            ),
            # vehicle_model handled by the ChoiceField above
            "alarm_type": forms.TextInput(
                attrs={"class": BASE_INPUT_CLASS, "placeholder": "Alarm type"}
            ),
            "severity": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "status": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "battery_pack_id_serial_number": forms.TextInput(
                attrs={"class": BASE_INPUT_CLASS}
            ),
            "asset_tag": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "affected_quantity": forms.NumberInput(
                attrs={"class": BASE_INPUT_CLASS, "min": "0"}
            ),
            "fault_code": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "target_closure_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "owner": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "reinspection_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "issue": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "cause": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "rca_methodology": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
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


class FirstNoticeForm(forms.ModelForm):
    # One list for the whole app (vehicle/alarm_types.py): same stored values and display names as the
    # auto-scan, the filters and every screen.
    ALARM_TYPE_OPTIONS = list(ALARM_TYPE_CHOICES)

    alarm_type = forms.ChoiceField(
        choices=ALARM_TYPE_OPTIONS,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Alarm Type",
    )

    ticket_type = forms.ChoiceField(
        choices=BatteryInterventionLog.TICKET_TYPE_CHOICES,
        required=False,
        initial=BatteryInterventionLog.TICKET_FAULT,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Ticket Type",
    )

    pm_category = forms.ChoiceField(
        choices=[('', '— Select Category —')] + BatteryInterventionLog.PM_CATEGORY_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Category",
    )

    alarm_type_other = forms.CharField(
        required=False,
        label="Other Alarm Type",
        widget=forms.TextInput(
            attrs={
                "class": BASE_INPUT_CLASS,
                "placeholder": "Specify alarm type",
            }
        ),
    )

    project_depot = forms.ChoiceField(
        choices=[],
        required=False,
        label="Depot",
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
    )

    vehicle_model = forms.ChoiceField(
        choices=[],
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
    )

    def __init__(self, *args, **kwargs):
        project_name = kwargs.pop("project_name", None)
        # The page builds these lists once and shares them; building them here is the fallback.
        prebuilt_models = kwargs.pop("model_choices", None)
        prebuilt_depots = kwargs.pop("depot_choices", None)
        super().__init__(*args, **kwargs)

        # The model allows a blank issue (older and auto-generated tickets), but a ticket raised
        # by hand has to say what happened. Editing an existing ticket that has no issue text yet is
        # not blocked, so those tickets can still be updated without having to invent one.
        is_blank_legacy_ticket = bool(self.instance and self.instance.pk and not (self.instance.issue or '').strip())
        self.fields['issue'].required = not is_blank_legacy_ticket
        self.fields['issue'].error_messages['required'] = 'Describe the issue.'

        self.fields['vehicle_model'].choices = (
            list(prebuilt_models) if prebuilt_models is not None else model_type_choices())

        depot_choices = list(prebuilt_depots) if prebuilt_depots is not None else depot_choices_for(project_name)

        instance = kwargs.get('instance')

        # If the existing record has an alarm_type not in our predefined list, add it so
        # the form doesn't strip the value silently on save.
        if instance and instance.alarm_type:
            existing_values = {val for val, _ in self.ALARM_TYPE_OPTIONS}
            stored = normalise_alarm(instance.alarm_type)   # an older spelling selects its current value
            if stored in existing_values:
                self.initial['alarm_type'] = stored
            elif instance.alarm_type not in existing_values:
                self.fields['alarm_type'].choices = (
                    list(self.fields['alarm_type'].choices)
                    + [(instance.alarm_type, instance.alarm_type)]
                )

        if not project_name and instance and instance.project_depot:
            if (instance.project_depot, instance.project_depot) not in depot_choices:
                depot_choices.append((instance.project_depot, instance.project_depot))

        self.fields['project_depot'].choices = depot_choices
        if instance and instance.project_depot:
            self.fields['project_depot'].initial = instance.project_depot

        if instance and instance.vehicle_model:
            self.fields['vehicle_model'].initial = instance.vehicle_model

    def clean(self):
        cleaned_data = super().clean()
        # A client that does not send the type must not turn an existing PM ticket into a fault.
        ticket_type = cleaned_data.get('ticket_type') or (
            self.instance.ticket_type if self.instance.pk else BatteryInterventionLog.TICKET_FAULT)
        cleaned_data['ticket_type'] = ticket_type
        alarm_type = cleaned_data.get('alarm_type')
        alarm_type_other = (cleaned_data.get('alarm_type_other') or '').strip()

        if ticket_type == BatteryInterventionLog.TICKET_PM:
            # Preventive Maintenance is filed under a category, not an alarm.
            if not cleaned_data.get('pm_category'):
                self.add_error('pm_category', 'Choose a category: BCS or HV / LV.')
            cleaned_data['alarm_type'] = ''
            cleaned_data['alarm_type_other'] = ''
            alarm_type = ''
        else:
            cleaned_data['pm_category'] = ''

        if alarm_type == 'other':
            if not alarm_type_other:
                self.add_error('alarm_type_other', 'Please specify the alarm type.')
            else:
                # typing a name from the list ("Thermal Runaway") stores its value, not the typed text
                cleaned_data['alarm_type'] = normalise_alarm(alarm_type_other)

        # Moving an issue to Resolved / Closed needs the resolution recorded first
        # (use the Mark resolved dialog, which records it and resolves in one step).
        status = cleaned_data.get('status')
        resolution = BatteryInterventionLog.RESOLUTION_STATUSES
        if status in resolution:
            if not self.instance.pk:
                self.add_error('status', 'A new issue starts as Open. Mark it resolved once the work is done.')
            elif self.instance.status not in resolution:
                missing = self.instance.missing_resolution_details()
                if missing:
                    self.add_error(
                        'status',
                        f"Add {', '.join(missing)} first. Use Mark resolved to record them and resolve the issue.",
                    )

        return cleaned_data

    class Meta:
        model = BatteryInterventionLog
        fields = [
            "issue_reported_date",
            "vehicle_number",
            "alarm_type",
            "ticket_type",
            "pm_category",
            "severity",
            "status",
            "project_depot",
            "vehicle_model",
            "issue",
        ]
        widgets = {
            "issue_reported_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "vehicle_number": forms.TextInput(
                attrs={
                    "class": BASE_INPUT_CLASS,
                    "data-vehicle-suggester": "true",
                    "placeholder": "Registration Number",
                }
            ),
            "severity": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "status": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "issue": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
        }


RCA_METHODOLOGY_CHOICES = [
    ('', '— Select Methodology —'),
    ('5_why', '5-Why'),
    ('fishbone', 'Fishbone / Ishikawa'),
    ('fault_tree', 'Fault Tree Analysis'),
    ('fmea', 'FMEA'),
    ('8d', '8D'),
    ('bow_tie', 'Bow-Tie Analysis'),
    ('pareto', 'Pareto Analysis'),
    ('drill_down', 'Drill-Down'),
]


class RCAUpdateForm(forms.ModelForm):

    rca_methodology = forms.ChoiceField(
        choices=RCA_METHODOLOGY_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="RCA Methodology",
    )

    class Meta:
        model = BatteryInterventionLog
        fields = [
            "issue_resolved_date",
            "cause",
            "rca_methodology",
            "rca_category",
            "solution",
            "preventive_measures",
            "observation",
            "remarks",
        ]
        widgets = {
            "issue_resolved_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "cause": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "rca_category": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "solution": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "preventive_measures": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "observation": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "remarks": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = kwargs.get('instance')
        if instance and instance.rca_methodology:
            existing = {v for v, _ in RCA_METHODOLOGY_CHOICES}
            if instance.rca_methodology not in existing:
                self.fields['rca_methodology'].choices = (
                    list(self.fields['rca_methodology'].choices)
                    + [(instance.rca_methodology, instance.rca_methodology)]
                )

    def clean(self):
        cleaned_data = super().clean()
        instance = self.instance
        if instance.pk and instance.status in BatteryInterventionLog.RESOLUTION_STATUSES:
            if not (cleaned_data.get('solution') or '').strip():
                self.add_error('solution', 'Solution is required once the issue is resolved.')
        return cleaned_data


class InterventionOperationalForm(forms.ModelForm):
    effectiveness_check = forms.ChoiceField(
        choices=BatteryInterventionLog.EFFECTIVENESS_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Effectiveness Check",
    )

    class Meta:
        model = BatteryInterventionLog
        fields = [
            "downtime_hours",
            "resolved_by",
            "external_team_involved",
            "external_team_name",
            "resolver_type",
            "effectiveness_check",
            "effectiveness_review_date",
            "review_date_30",
            "review_date_60",
            "target_closure_date",
            "owner",
            "reinspection_date",
            "battery_pack_id_serial_number",
            "asset_tag",
            "affected_quantity",
            "fault_code",
        ]
        widgets = {
            "downtime_hours": forms.NumberInput(
                attrs={"class": BASE_INPUT_CLASS, "step": "0.1"}
            ),
            "external_team_involved": forms.CheckboxInput(attrs={"data-external-toggle": "true"}),
            "external_team_name": forms.TextInput(
                attrs={"class": BASE_INPUT_CLASS, "maxlength": "150", "placeholder": "External team or company"}
            ),
            "resolver_type": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "effectiveness_review_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "review_date_30": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "review_date_60": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "target_closure_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "owner": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "reinspection_date": forms.DateInput(
                attrs={"class": BASE_INPUT_CLASS, "type": "date"}
            ),
            "battery_pack_id_serial_number": forms.TextInput(
                attrs={"class": BASE_INPUT_CLASS}
            ),
            "asset_tag": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "affected_quantity": forms.NumberInput(
                attrs={"class": BASE_INPUT_CLASS, "min": "0"}
            ),
            "fault_code": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
        }

    def __init__(self, *args, **kwargs):
        project_name = kwargs.pop('project_name', None)
        prebuilt_resolvers = kwargs.pop('resolver_choices', None)
        super().__init__(*args, **kwargs)
        instance = kwargs.get('instance')
        current_val = (instance.resolved_by or '') if instance and instance.pk else ''
        resolver_choices = (
            with_current_resolver(prebuilt_resolvers, current_val) if prebuilt_resolvers is not None
            else _get_resolver_choices(project_name=project_name, current_value=current_val)
        )
        self.fields['resolved_by'] = forms.ChoiceField(
            choices=resolver_choices,
            required=False,
            label="Resolved By",
            widget=forms.Select(attrs={
                "class": BASE_SELECT_CLASS,
                "data-resolver-select": "true",
            }),
        )

    def clean(self):
        cleaned_data = super().clean()
        instance = self.instance
        name, team_errors = clean_team(
            instance, bool(cleaned_data.get('external_team_involved')),
            cleaned_data.get('external_team_name'), cleaned_data.get('resolver_type') or '')
        for field, messages in team_errors.items():
            self.add_error(field if field in self.fields else None, messages[0])
        cleaned_data['external_team_name'] = name
        if instance.pk and instance.status in BatteryInterventionLog.RESOLUTION_STATUSES:
            if cleaned_data.get('resolved_by') in (None, '', '__other__'):
                self.add_error('resolved_by', 'Resolved By is required once the issue is resolved.')
            if cleaned_data.get('downtime_hours') is None:
                self.add_error('downtime_hours', 'Downtime is required once the issue is resolved.')
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        resolved_by = self.cleaned_data.get("resolved_by", "")
        if resolved_by == "__other__":
            resolved_by = ""
        instance.resolved_by = resolved_by
        # The cleaned name is blank when the team is switched off, even if the field was not posted.
        instance.external_team_name = self.cleaned_data.get('external_team_name', '')
        if commit:
            instance.save()
        return instance


class RiskAssessmentForm(forms.ModelForm):

    HAZARD_TYPE_CHOICES = [
        ('', '— Select Hazard Type —'),
        ('thermal_overheating', 'Thermal / Overheating'),
        ('electrical_fault', 'Electrical Fault'),
        ('cell_imbalance', 'Cell Imbalance'),
        ('bms_failure', 'BMS Failure'),
        ('physical_damage', 'Physical Damage'),
        ('chemical_leakage', 'Chemical Leakage'),
        ('capacity_degradation', 'Capacity Degradation'),
        ('overcharge', 'Overcharge'),
        ('over_discharge', 'Over-discharge'),
        ('pdu', 'PDU (Power Distribution Unit)'),
        ('external_factor', 'External Factor'),
    ]

    HAZARD_SCOPE_CHOICES = [
        ('', '— Select Scope —'),
        ('single_cell', 'Single Cell'),
        ('module', 'Module'),
        ('pack', 'Pack'),
        ('vehicle', 'Vehicle'),
        ('fleet', 'Fleet'),
        ('facility', 'Facility'),
    ]

    hazard_type = forms.ChoiceField(
        choices=HAZARD_TYPE_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Hazard Type",
    )

    hazard_scope = forms.ChoiceField(
        choices=HAZARD_SCOPE_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": BASE_SELECT_CLASS}),
        label="Hazard Scope",
    )

    class Meta:
        model = RiskAssessment
        fields = [
            "hazard_type",
            "hazard_scope",
            "likelihood",
            "severity",
            "detectability",
            "current_controls",
            "detection_gap",
            "regulatory_notification_required",
            "insurance_notification_required",
        ]
        widgets = {
            # likelihood / severity / detectability are rendered as custom rating
            # buttons in the template; these hidden-number inputs hold the values.
            "likelihood": forms.NumberInput(attrs={
                "class": BASE_INPUT_CLASS,
                "min": "1", "max": "5",
                "id": "id_risk-likelihood",
            }),
            "severity": forms.NumberInput(attrs={
                "class": BASE_INPUT_CLASS,
                "min": "1", "max": "5",
                "id": "id_risk-severity",
            }),
            "detectability": forms.NumberInput(attrs={
                "class": BASE_INPUT_CLASS,
                "min": "1", "max": "5",
                "id": "id_risk-detectability",
            }),
            "current_controls": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "detection_gap": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = kwargs.get('instance')
        if instance:
            # Append existing value if not in predefined choices (backward compat)
            if instance.hazard_type:
                existing = {v for v, _ in self.HAZARD_TYPE_CHOICES}
                if instance.hazard_type not in existing:
                    self.fields['hazard_type'].choices = (
                        list(self.fields['hazard_type'].choices)
                        + [(instance.hazard_type, instance.hazard_type)]
                    )
            if instance.hazard_scope:
                existing = {v for v, _ in self.HAZARD_SCOPE_CHOICES}
                if instance.hazard_scope not in existing:
                    self.fields['hazard_scope'].choices = (
                        list(self.fields['hazard_scope'].choices)
                        + [(instance.hazard_scope, instance.hazard_scope)]
                    )


class CAPAActionForm(forms.ModelForm):
    class Meta:
        model = CAPAAction
        fields = [
            "action_type",
            "action_description",
            "owner",
            "due_date",
            "completion_date",
            "status",
            "verification_30_day",
            "verification_60_day",
            "verification_90_day",
            "verification_notes",
            "requires_change_control",
        ]
        widgets = {
            "action_type": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "action_description": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "owner": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "due_date": forms.DateInput(attrs={"class": BASE_INPUT_CLASS, "type": "date"}),
            "completion_date": forms.DateInput(attrs={"class": BASE_INPUT_CLASS, "type": "date"}),
            "status": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "verification_30_day": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "verification_60_day": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "verification_90_day": forms.Select(attrs={"class": BASE_SELECT_CLASS}),
            "verification_notes": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
        }

    def clean(self):
        cleaned = super().clean()
        # Preventive Maintenance has no effectiveness checks: keep them at Pending whatever was sent.
        if cleaned.get('action_type') in CAPAAction.NO_EFFECTIVENESS_CHECK_TYPES:
            for field in ('verification_30_day', 'verification_60_day', 'verification_90_day'):
                cleaned[field] = 'pending'
        return cleaned


class LessonsLearnedForm(forms.ModelForm):
    class Meta:
        model = LessonsLearned
        fields = [
            "summary",
            "what_worked_well",
            "what_failed",
            "key_insight",
            "recommendations",
            "failure_mode_tag",
            "resolution_approach_tag",
            "time_to_detect_hours",
            "time_to_resolve_hours",
            "recurrence_count",
        ]
        widgets = {
            "summary": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "what_worked_well": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "what_failed": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "key_insight": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "recommendations": forms.Textarea(attrs={"class": BASE_TEXTAREA_CLASS, "rows": 3}),
            "failure_mode_tag": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "resolution_approach_tag": forms.TextInput(attrs={"class": BASE_INPUT_CLASS}),
            "time_to_detect_hours": forms.NumberInput(attrs={"class": BASE_INPUT_CLASS, "step": "0.1"}),
            "time_to_resolve_hours": forms.NumberInput(attrs={"class": BASE_INPUT_CLASS, "step": "0.1"}),
            "recurrence_count": forms.NumberInput(attrs={"class": BASE_INPUT_CLASS, "min": "0"}),
        }
