from django.db import models


class ApiUsageLog(models.Model):
    """
    Per-request usage log. Written by the FastAPI middleware, read here.

    The table is RANGE-partitioned by day in Postgres and created by raw SQL,
    so Django does not manage it (see migration 00XX). Retention is 15 days,
    enforced by dropping whole partitions rather than deleting rows.
    """

    id = models.BigAutoField(primary_key=True)

    # Null for requests that never authenticated (401), which is worth keeping:
    # a spike of them is a key-guessing signal.
    user = models.ForeignKey(
        "dashboard.ApiAuth",
        db_column="user_id",
        on_delete=models.DO_NOTHING,
        related_name="usage_logs",
        null=True,
        blank=True,
        # No database-level FK. It costs a check on every insert into a
        # high-write table, and buys nothing the rollup needs.
        db_constraint=False,
    )
    username = models.CharField(max_length=255, null=True, blank=True)

    method = models.CharField(max_length=10)

    # The matched route template, e.g. "/api/v1/vehicle/{vehicle_id}", never
    # the substituted URL. Raw paths would make endpoint cardinality unbounded
    # and drag query strings into long-term storage.
    endpoint = models.TextField()

    status_code = models.SmallIntegerField()
    duration_ms = models.IntegerField()
    requested_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "tmpl_api_usage_log"
        verbose_name = "API usage log"
        verbose_name_plural = "API usage logs"
        ordering = ("-requested_at",)

    def __str__(self):
        return f"{self.username or 'anonymous'} {self.method} {self.endpoint} [{self.status_code}]"


class ApiUsageSummary(models.Model):
    """
    Daily rollup of ApiUsageLog, kept indefinitely for trend analysis.

    One row per (day, user, endpoint). Written by the rollup job on D+1, long
    before the raw partition for day D is dropped on D+15.
    """

    usage_date = models.DateField()

    user = models.ForeignKey(
        "dashboard.ApiAuth",
        db_column="user_id",
        on_delete=models.DO_NOTHING,
        related_name="usage_summaries",
        db_constraint=False,
    )
    username = models.CharField(max_length=255)
    endpoint = models.TextField()

    request_count = models.BigIntegerField(default=0)
    error_count = models.BigIntegerField(default=0, help_text="5xx responses")
    throttled_count = models.BigIntegerField(default=0, help_text="429 responses")
    blocked_count = models.BigIntegerField(default=0, help_text="403, suspended token")

    # The sum, not the average. An average cannot be re-averaged across days
    # without weighting, and the weights are only recoverable if the sum is
    # stored. SUM(total_duration_ms) / SUM(request_count) is then exact over
    # any date range.
    total_duration_ms = models.BigIntegerField(default=0)
    max_duration_ms = models.IntegerField(default=0)

    # Accurate for its own day only. Percentiles are not re-aggregatable, so a
    # "p95 for the month" derived from these is an approximation, not a fact.
    p95_duration_ms = models.IntegerField(null=True, blank=True)

    # Busiest single minute that day. Daily totals cannot tell you what to set
    # a user's rate_limit to; this can.
    peak_minute_count = models.IntegerField(default=0)

    class Meta:
        db_table = "tmpl_api_usage_summary"
        verbose_name = "API usage summary"
        verbose_name_plural = "API usage summaries"
        ordering = ("-usage_date", "username")
        constraints = [
            models.UniqueConstraint(
                fields=("usage_date", "user", "endpoint"),
                name="uniq_usage_summary_day_user_endpoint",
            ),
        ]
        indexes = [
            models.Index(fields=("usage_date",), name="idx_summary_date"),
            models.Index(fields=("user", "usage_date"), name="idx_summary_user_date"),
        ]

    def __str__(self):
        return f"{self.usage_date} {self.username} {self.endpoint} ({self.request_count})"

    @property
    def avg_duration_ms(self):
        if not self.request_count:
            return None
        return round(self.total_duration_ms / self.request_count, 2)
