from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import UserProfile, RevisionHistory


class UserProfileInline(admin.StackedInline):
    """Inline admin for UserProfile - shows profile fields within User admin"""
    model = UserProfile
    can_delete = False
    verbose_name_plural = 'Profile Information'
    fields = ('msal_connected', 'created_at', 'updated_at')
    readonly_fields = ('created_at', 'updated_at')


class ExtendedUserAdmin(BaseUserAdmin):
    """Extended User admin that displays all user fields plus profile fields"""
    inlines = (UserProfileInline,)
    
    # Display user fields + profile information in list view
    list_display = (
        'username', 'email', 'first_name', 'last_name', 
        'is_active', 'is_staff', 'get_msal_connected', 
        'get_auth_method', 'date_joined'
    )
    
    # Add profile-based filters
    list_filter = (
        'is_staff', 'is_superuser', 'is_active', 
        'profile__msal_connected', 'date_joined'
    )
    
    # Search across user and profile fields
    search_fields = ('username', 'first_name', 'last_name', 'email')
    
    def get_msal_connected(self, obj):
        """Display MSAL connection status"""
        if hasattr(obj, 'profile'):
            return obj.profile.msal_connected
        return False
    get_msal_connected.boolean = True
    get_msal_connected.short_description = 'MSAL Connected'
    
    def get_auth_method(self, obj):
        """Display authentication method"""
        if hasattr(obj, 'profile'):
            return obj.profile.auth_method
        return 'Unknown'
    get_auth_method.short_description = 'Auth Method'


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    """Dedicated admin for UserProfile that shows all user + profile data"""
    
    # Display all relevant user and profile fields
    list_display = (
        'get_username', 'get_email', 'get_first_name', 'get_last_name',
        'msal_connected', 'get_auth_method', 'created_at', 'updated_at'
    )
    
    # Filters for profile and user data
    list_filter = (
        'msal_connected', 'created_at', 'user__is_active', 
        'user__is_staff', 'user__date_joined'
    )
    
    # Search across user fields through the relationship
    search_fields = (
        'user__username', 'user__email', 'user__first_name', 
        'user__last_name'
    )
    
    readonly_fields = ('created_at', 'updated_at')
    ordering = ('-created_at',)
    
    fieldsets = (
        ('User Information', {
            'fields': ('user',),
            'description': 'Associated Django user account'
        }),
        ('Authentication Details', {
            'fields': ('msal_connected',),
            'description': 'Track how the user was created/authenticated'
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    # Methods to display user fields in UserProfile admin
    def get_username(self, obj):
        return obj.user.username
    get_username.short_description = 'Username'
    get_username.admin_order_field = 'user__username'
    
    def get_email(self, obj):
        return obj.user.email
    get_email.short_description = 'Email'
    get_email.admin_order_field = 'user__email'
    
    def get_first_name(self, obj):
        return obj.user.first_name
    get_first_name.short_description = 'First Name'
    get_first_name.admin_order_field = 'user__first_name'
    
    def get_last_name(self, obj):
        return obj.user.last_name
    get_last_name.short_description = 'Last Name'
    get_last_name.admin_order_field = 'user__last_name'
    
    def get_auth_method(self, obj):
        return obj.auth_method
    get_auth_method.short_description = 'Auth Method'


# Unregister default User admin and register our extended version
admin.site.unregister(User)
admin.site.register(User, ExtendedUserAdmin)


@admin.register(RevisionHistory)
class RevisionHistoryAdmin(admin.ModelAdmin):
    """Admin for RevisionHistory that auto-fills created_by and version.

    - If a user creates a RevisionHistory via the admin, `created_by` will be set
      to the logged-in user when saving (if not already set).
    - If `version` is blank on creation, it will be computed from the latest
      RevisionHistory using the model helper `next_version()`.
    """

    list_display = ('version', 'title', 'created_by_email', 'is_published', 'created_at')
    # Keep only timestamps readonly; allow admins to edit version and created_by_email (prefilled).
    readonly_fields = ('created_at',)
    search_fields = ('version', 'title', 'description', 'created_by_email')
    list_filter = ('is_published', 'created_at')
    # Single, plain form (no tabs). Show version and created_by_email as editable inputs
    # prefilled in add view so admins can override them if needed.
    fieldsets = (
        (None, {
            'fields': ('version', 'created_by_email', 'title', 'description', 'is_published', 'effective_date', 'created_at'),
        }),
    )

    def save_model(self, request, obj, form, change):
        # Ensure FK link to current user is set so we can retain relational info.
        try:
            obj.created_by = request.user
        except Exception:
            obj.created_by = None

        # Respect any value the admin provided for created_by_email in the form; if
        # they left it blank, default to request.user.email.
        try:
            form_email = None
            if form is not None:
                form_email = form.cleaned_data.get('created_by_email') if hasattr(form, 'cleaned_data') else None
            if form_email:
                obj.created_by_email = form_email
            else:
                obj.created_by_email = request.user.email or None
        except Exception:
            # leave as-is if something goes wrong
            pass

        # Compute version only if not provided by the admin form (allow overrides).
        if not getattr(obj, 'version', None):
            try:
                obj.version = obj.__class__.next_version()
            except Exception:
                if not obj.version:
                    obj.version = '1.0.0'

        super().save_model(request, obj, form, change)

    def get_changeform_initial_data(self, request):
        """Provide initial values for the add form so readonly fields show expected values.

        - `version` is shown as the next semantic version (1.0.0 style).
        - `created_by_email` is prefilled with the logged-in user's email.
        """
        initial = super().get_changeform_initial_data(request) or {}
        try:
            initial['version'] = RevisionHistory.next_version()
        except Exception:
            initial['version'] = '1.0.0'

        try:
            initial['created_by_email'] = request.user.email or ''
        except Exception:
            initial['created_by_email'] = ''

        return initial
