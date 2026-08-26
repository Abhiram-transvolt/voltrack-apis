from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import AdminSplitDateTime
from django.utils.html import format_html, format_html_join

from .models import ApiAuth, ApiEndpoint


# ============================================================================
# Endpoints — read-only, FastAPI owns the data
# ============================================================================

@admin.register(ApiEndpoint)
class ApiEndpointAdmin(admin.ModelAdmin):
    list_display = ("code", "section", "method", "endpoint", "active")
    list_filter = ("section", "active", "method")
    search_fields = ("endpoint", "section")
    ordering = ("section", "endpoint")

    def has_add_permission(self, request):
        return False  # FastAPI's startup sync owns this table

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ============================================================================
# Tokens — the actual admin surface: per-endpoint access and limits
# ============================================================================

class ApiAuthForm(forms.ModelForm):
    """
    Builds one checkbox + one limit field per active endpoint, grouped by
    section via ApiAuthAdmin.get_fieldsets(). Field names are namespaced by
    endpoint code (grant_<code> / limit_<code>) since the endpoint set is only
    known at request time, not at class-definition time.
    """

    class Meta:
        model = ApiAuth
        fields = ["username", "access_key", "ttl", "rate_limit", "access_mode"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # get_form() below bypasses ModelAdmin's usual formfield_callback (it
        # has to, for the dynamic per-endpoint fields), which also skips
        # Django's normal widget substitution for admin forms. Restore the
        # one that matters for usability: a real date/time picker for ttl,
        # instead of the bare DateTimeField default of a single text box.
        # Both the field type and the widget have to change together —
        # AdminSplitDateTime submits two values (a list), which a plain
        # DateTimeField's to_python() cannot parse; SplitDateTimeField is
        # the one built to combine them back into a single datetime.
        self.fields["ttl"] = forms.SplitDateTimeField(
            widget=AdminSplitDateTime(), required=True,
            help_text=self.fields["ttl"].help_text,
        )

        self.endpoints = list(ApiEndpoint.objects.filter(active=True).order_by("section", "endpoint"))
        current = (self.instance.endpoint_access or {}) if self.instance.pk else {}

        for ep in self.endpoints:
            code = str(ep.code)
            granted = code in current
            override = current.get(code)

            self.fields[f"grant_{ep.code}"] = forms.BooleanField(
                required=False, initial=granted,
                label=f"{ep.method} {ep.endpoint}",
            )
            self.fields[f"limit_{ep.code}"] = forms.IntegerField(
                required=False, min_value=0, initial=override,
                label="limit/min (blank = account default, 0 = suspend just this endpoint)",
            )

    def save(self, commit=True):
        instance = super().save(commit=False)

        access = {}
        for ep in self.endpoints:
            if self.cleaned_data.get(f"grant_{ep.code}"):
                limit = self.cleaned_data.get(f"limit_{ep.code}")
                access[str(ep.code)] = limit  # None (blank) = granted, no override

        instance.endpoint_access = access
        if commit:
            instance.save()
        return instance


@admin.register(ApiAuth)
class ApiAuthAdmin(admin.ModelAdmin):
    form = ApiAuthForm

    class Media:
        css = {"all": ("access_control/endpoint_grid.css",)}
        js = ("access_control/endpoint_grid.js",)

    def get_form(self, request, obj=None, **kwargs):
        """
        Bypass ModelAdmin's normal modelform_factory field-list validation.

        That machinery checks every fieldset field name against a Meta.fields
        list built at class-definition time — but grant_<code>/limit_<code>
        only exist once ApiAuthForm.__init__ runs against a real instance
        (the endpoint set isn't known statically). Returning the form class
        directly skips that check; the fields still exist on the bound
        instance by the time AdminForm renders the fieldsets, so layout is
        unaffected.
        """
        return self.form

    list_display = ("username", "access_mode", "rate_limit", "granted_endpoint_count",
                     "ttl", "is_expired")
    list_filter = ("access_mode",)
    search_fields = ("username", "access_key")
    readonly_fields = ("permitted_endpoints_summary", "created_at", "updated_at")

    def is_expired(self, obj):
        from django.utils import timezone
        return obj.ttl is not None and obj.ttl < timezone.now()
    is_expired.boolean = True

    def granted_endpoint_count(self, obj):
        return obj.granted_endpoint_count
    granted_endpoint_count.short_description = "Endpoints granted"

    def permitted_endpoints_summary(self, obj):
        """
        Human-readable view of a token's grants — what "see permitted
        endpoints per user" actually means on screen, grouped by section
        instead of a raw JSON dict.
        """
        if not obj.pk:
            return "(save the token first)"

        access = obj.endpoint_access or {}
        if not access:
            if obj.access_mode == ApiAuth.RESTRICTED:
                return format_html(
                    '<span style="color:#b91c1c">No endpoints granted — this '
                    'restricted token cannot call anything.</span>'
                )
            return "No overrides configured — every endpoint uses the account default."

        codes = {ep.code: ep for ep in ApiEndpoint.objects.filter(code__in=[int(c) for c in access])}
        by_section = {}
        for code_str, limit in access.items():
            ep = codes.get(int(code_str))
            section = ep.section if ep else "(unknown — endpoint retired or code invalid)"
            by_section.setdefault(section, []).append((ep, code_str, limit))

        # Every fragment goes through format_html with its dynamic content as
        # an ARGUMENT, never interpolated into the template string first.
        # Route templates contain literal "{" ("/api/v1/batch/status/{job_id}"),
        # and format_html/.format() treats "{...}" in the template string
        # itself as a placeholder — building the row with an f-string and only
        # THEN wrapping it in format_html() sent that literal brace through as
        # if it were one, raising KeyError('job_id'). format_html_join keeps
        # the wrapping HTML literal and escapes each field's actual value.
        section_rows = []
        for section in sorted(by_section):
            section_rows.append(
                format_html("<tr><td colspan='2' style='padding-top:12px'><b>{}</b></td></tr>", section)
            )

            def endpoint_row(item):
                ep, code_str, limit = item
                label = ep.endpoint if ep else f"code {code_str}"
                if limit is None:
                    default = obj.rate_limit or "server default"
                    limit_display = format_html("account default ({}/min)", default)
                elif limit == 0:
                    limit_display = format_html('<span style="color:#b91c1c">SUSPENDED</span>')
                else:
                    limit_display = format_html("{}/min", limit)
                return (label, limit_display)

            section_rows.append(format_html_join(
                "",
                "<tr><td style='padding-left:16px'>{}</td><td>{}</td></tr>",
                (endpoint_row(item) for item in sorted(by_section[section], key=lambda r: r[1] or ""))
            ))

        return format_html(
            '<table style="border-collapse:collapse">{}</table>',
            format_html_join("", "{}", ((row,) for row in section_rows)),
        )
    permitted_endpoints_summary.short_description = "Permitted endpoints"

    def get_fieldsets(self, request, obj=None):
        base = [
            (None, {"fields": ["username", "access_key", "ttl", "rate_limit", "access_mode"]}),
            ("Summary", {"fields": ["permitted_endpoints_summary"]}),
        ]

        endpoints = ApiEndpoint.objects.filter(active=True).order_by("section", "endpoint")
        sections = {}
        for ep in endpoints:
            sections.setdefault(ep.section, []).append(ep)

        for section, eps in sections.items():
            fields = []
            for ep in eps:
                fields.append(f"grant_{ep.code}")
                fields.append(f"limit_{ep.code}")
            base.append((section, {"fields": fields, "classes": ["collapse"]}))

        return base
