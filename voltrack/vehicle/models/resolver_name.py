from django.db import models


class ResolverName(models.Model):
    """
    Curated list of resolver/technician names for battery intervention logs.
    Stored separately so admins can manage them without touching log records.
    Entries are shown in a dropdown on the Intervention form to prevent
    free-text spelling variations.
    """

    name = models.CharField(
        max_length=150,
        unique=True,
        help_text="Full name of the resolver / technician",
    )

    project = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Project associated with the resolver",
    )

    team = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Team to which the resolver belongs",
    )

    depot = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Depot location of the resolver",
    )

    designation = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Designation or role of the resolver",
    )

    KIND_FIELD = 'field_team'
    KIND_EXTERNAL = 'external_team'
    KIND_CHOICES = [(KIND_FIELD, 'Field Team'), (KIND_EXTERNAL, 'External Team')]

    kind = models.CharField(
        max_length=20,
        choices=KIND_CHOICES,
        default=KIND_FIELD,
        help_text="Field Team (our own people) or External Team (vendor / OEM / contractor)",
    )

    is_active = models.BooleanField(
        default=True,
        help_text="Inactive names are hidden from the dropdown but kept for history",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Resolver Name'
        verbose_name_plural = 'Resolver Names'

    def __str__(self):
        return self.name