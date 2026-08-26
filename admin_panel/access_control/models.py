from django.db import models


class ApiEndpoint(models.Model):
    """
    Registry of every route the FastAPI service serves, one row per endpoint.

    Owned by FastAPI: a startup sync walks its route table and upserts rows
    here, assigning each new endpoint the next unused code and marking removed
    ones inactive. Django never creates or writes rows here, it only reads
    this to populate grant pickers and to validate the codes stored in
    ApiAuth.endpoint_access.

    `code` is not an auto-increment id: FastAPI assigns it explicitly and a
    retired code is never reused, so a stale grant can never silently start
    pointing at a different endpoint.
    """

    code = models.SmallIntegerField(primary_key=True)

    # Grouping label for the admin UI only, not an enforcement boundary. Comes
    # from the route's FastAPI tag, e.g. "Battery Analytics".
    section = models.CharField(max_length=255)

    # Route template, e.g. "/api/v1/vehicle/{vehicle_id}", never a substituted
    # URL.
    endpoint = models.TextField(unique=True)

    method = models.CharField(max_length=10)

    # False once the route disappears from the live app. A grant referencing
    # an inactive code still resolves, it just flags as orphaned in the admin
    # rather than silently 403ing with no explanation.
    active = models.BooleanField(default=True)

    created_at = models.DateTimeField()
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        managed = False
        db_table = "tmpl_api_endpoint"
        verbose_name = "API endpoint"
        verbose_name_plural = "API endpoints"
        ordering = ("section", "endpoint")

    def __str__(self):
        marker = "" if self.active else " (retired)"
        return f"[{self.code}] {self.method} {self.endpoint}{marker}"


class ApiAuth(models.Model):
    """
    An API token. This is where per-endpoint access and rate limits are set.

    endpoint_access is a JSON dict of {endpoint_code: limit_per_minute}:
        code absent      -> in 'restricted' mode, not granted (403)
                             in 'open' mode, allowed at the account default
        code -> null      -> granted, no override (uses the account default)
        code -> N          -> granted, limit is N per minute (0 = suspended
                              for just this one endpoint)

    access_mode decides what an absent code means: 'open' allows everything
    not explicitly restricted, 'restricted' allows only what's listed.
    """

    OPEN, RESTRICTED = "open", "restricted"
    ACCESS_MODE_CHOICES = [(OPEN, "Open — everything allowed unless listed as 0"),
                            (RESTRICTED, "Restricted — only listed endpoints work")]

    id = models.BigAutoField(primary_key=True)
    username = models.CharField(max_length=255, unique=True)
    access_key = models.TextField(unique=True)
    ttl = models.DateTimeField(help_text="Token expires after this timestamp.")
    rate_limit = models.IntegerField(
        null=True, blank=True,
        help_text="Account-wide default, per minute. Used by any endpoint "
                   "without its own override. Blank uses the server default; "
                   "0 suspends the whole token.",
    )
    access_mode = models.CharField(max_length=20, choices=ACCESS_MODE_CHOICES, default=OPEN)
    endpoint_access = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = False
        db_table = "tmpl_api_auth"
        verbose_name = "API token"
        verbose_name_plural = "API tokens"
        ordering = ("username",)

    def __str__(self):
        return self.username

    @property
    def granted_endpoint_count(self):
        return len(self.endpoint_access or {})
