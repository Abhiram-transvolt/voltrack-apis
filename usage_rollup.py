"""
Daily Usage Rollup

Summarizes one UTC day of tmpl_api_usage_log into tmpl_api_usage_summary, at
(usage_date, user_id, endpoint) grain, and records completion in
tmpl_api_usage_rollup_log so partition_maintenance.py can tell "this day had
no traffic" apart from "this day was never rolled up".

Timezone handling
------------------
The database session timezone is Asia/Kolkata (confirmed via `SHOW timezone`),
and tmpl_api_usage_log's partitions are bounded at UTC midnight — so a plain
`requested_at::date` cast would silently return the IST calendar date, one
day out of step with which partition a row actually lives in. Every boundary
here is instead a timezone-aware Python datetime bound to a query parameter,
which Postgres compares against the timestamptz column exactly, with no
dependence on session timezone at all.

Usage
-----
    python usage_rollup.py                  # rolls up yesterday (UTC)
    python usage_rollup.py --date 2026-08-19
    python usage_rollup.py --since 2026-08-10 --until 2026-08-19   # backfill

Idempotent: safe to re-run any date, including one already rolled up —
INSERT ... ON CONFLICT DO UPDATE means a re-run reflects current data, not
duplicate rows.
"""

import sys
import argparse
import logging
from datetime import datetime, date, timedelta, timezone

from sqlalchemy import create_engine, text

sys.path.insert(0, __file__.rsplit("\\", 1)[0] if "\\" in __file__ else ".")
from api_auth_service import DATABASE_URL

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

# Per-endpoint, per-user rollup for one UTC day. Percentile and peak-minute
# are computed in a second pass (see ROLLUP_SQL) because a single GROUP BY
# cannot express both "per (user, endpoint) totals" and "busiest minute"
# without the busiest-minute subquery being computed at minute grain first.
ROLLUP_SQL = text("""
    INSERT INTO tmpl_api_usage_summary (
        usage_date, user_id, username, endpoint,
        request_count, error_count, throttled_count, blocked_count,
        total_duration_ms, max_duration_ms, p95_duration_ms, peak_minute_count
    )
    SELECT d.usage_date, d.user_id, d.username, d.endpoint,
           d.request_count, d.error_count, d.throttled_count, d.blocked_count,
           d.total_duration_ms, d.max_duration_ms, d.p95_duration_ms,
           COALESCE(p.peak_minute_count, 0)
    FROM (
        SELECT :usage_date                                  AS usage_date,
               user_id,
               MAX(username)                                AS username,
               endpoint,
               COUNT(*)                                      AS request_count,
               COUNT(*) FILTER (WHERE status_code >= 500)    AS error_count,
               COUNT(*) FILTER (WHERE status_code = 429)     AS throttled_count,
               COUNT(*) FILTER (WHERE status_code = 403)     AS blocked_count,
               SUM(duration_ms)::bigint                      AS total_duration_ms,
               MAX(duration_ms)                              AS max_duration_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)::int AS p95_duration_ms
        FROM tmpl_api_usage_log
        WHERE requested_at >= :start_utc AND requested_at < :end_utc
          AND user_id IS NOT NULL
        GROUP BY user_id, endpoint
    ) d
    LEFT JOIN (
        SELECT user_id, endpoint, MAX(per_minute) AS peak_minute_count
        FROM (
            SELECT user_id, endpoint,
                   date_trunc('minute', requested_at) AS minute,
                   COUNT(*) AS per_minute
            FROM tmpl_api_usage_log
            WHERE requested_at >= :start_utc AND requested_at < :end_utc
              AND user_id IS NOT NULL
            GROUP BY user_id, endpoint, date_trunc('minute', requested_at)
        ) m
        GROUP BY user_id, endpoint
    ) p ON p.user_id = d.user_id AND p.endpoint = d.endpoint
    ON CONFLICT (usage_date, user_id, endpoint) DO UPDATE SET
        username           = EXCLUDED.username,
        request_count       = EXCLUDED.request_count,
        error_count         = EXCLUDED.error_count,
        throttled_count     = EXCLUDED.throttled_count,
        blocked_count       = EXCLUDED.blocked_count,
        total_duration_ms   = EXCLUDED.total_duration_ms,
        max_duration_ms     = EXCLUDED.max_duration_ms,
        p95_duration_ms     = EXCLUDED.p95_duration_ms,
        peak_minute_count   = EXCLUDED.peak_minute_count
""")

RECORD_COMPLETION_SQL = text("""
    INSERT INTO tmpl_api_usage_rollup_log (usage_date, rolled_up_at, summary_rows, log_rows)
    VALUES (:usage_date, now(), :summary_rows, :log_rows)
    ON CONFLICT (usage_date) DO UPDATE SET
        rolled_up_at = now(),
        summary_rows = EXCLUDED.summary_rows,
        log_rows     = EXCLUDED.log_rows
""")


def utc_bounds(target: date) -> tuple:
    """The [start, end) UTC instant bounds for one calendar day."""
    start = datetime(target.year, target.month, target.day, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def rollup_day(target: date) -> dict:
    """
    Roll up one UTC day. Returns a small dict of counts for logging/tests.

    Runs the aggregate insert and the log-row count in the same transaction,
    then reconciles them: SUM(request_count) from what was just written must
    equal COUNT(*) from the source log for the same window, or something is
    wrong with the query (or the data) and it needs a human, not a silent pass.
    """
    start_utc, end_utc = utc_bounds(target)

    with engine.begin() as conn:
        result = conn.execute(ROLLUP_SQL, {
            "usage_date": target, "start_utc": start_utc, "end_utc": end_utc,
        })
        summary_rows = result.rowcount

        log_rows = conn.execute(text("""
            SELECT COUNT(*) FROM tmpl_api_usage_log
            WHERE requested_at >= :start_utc AND requested_at < :end_utc
        """), {"start_utc": start_utc, "end_utc": end_utc}).scalar()

        # user_id IS NOT NULL rows are what the summary can hold (its user_id
        # column is NOT NULL) — 401s with no resolved user are excluded by
        # design, not lost, they're outside what a per-user summary can express.
        summed_requests = conn.execute(text("""
            SELECT COALESCE(SUM(request_count), 0) FROM tmpl_api_usage_summary
            WHERE usage_date = :usage_date
        """), {"usage_date": target}).scalar()

        attributable_log_rows = conn.execute(text("""
            SELECT COUNT(*) FROM tmpl_api_usage_log
            WHERE requested_at >= :start_utc AND requested_at < :end_utc
              AND user_id IS NOT NULL
        """), {"start_utc": start_utc, "end_utc": end_utc}).scalar()

        conn.execute(RECORD_COMPLETION_SQL, {
            "usage_date": target, "summary_rows": summary_rows, "log_rows": log_rows,
        })

    if summed_requests != attributable_log_rows:
        logger.error(
            "Reconciliation mismatch for %s: summary sums to %d requests, "
            "log has %d attributable rows. Investigate before trusting this day's summary.",
            target, summed_requests, attributable_log_rows
        )
    else:
        logger.info(
            "Rolled up %s: %d summary row(s) from %d log row(s) (%d anonymous/unattributed excluded)",
            target, summary_rows, log_rows, log_rows - attributable_log_rows
        )

    return {
        "usage_date": target, "summary_rows": summary_rows,
        "log_rows": log_rows, "reconciled": summed_requests == attributable_log_rows,
    }


def main():
    parser = argparse.ArgumentParser(description="Roll up tmpl_api_usage_log into tmpl_api_usage_summary.")
    parser.add_argument("--date", help="Single UTC date to roll up, YYYY-MM-DD. Default: yesterday.")
    parser.add_argument("--since", help="Backfill start date, YYYY-MM-DD (inclusive).")
    parser.add_argument("--until", help="Backfill end date, YYYY-MM-DD (inclusive). Requires --since.")
    args = parser.parse_args()

    if args.since:
        start = datetime.strptime(args.since, "%Y-%m-%d").date()
        end = datetime.strptime(args.until, "%Y-%m-%d").date() if args.until else start
        day = start
        results = []
        while day <= end:
            results.append(rollup_day(day))
            day += timedelta(days=1)
        failed = [r["usage_date"] for r in results if not r["reconciled"]]
        if failed:
            logger.error("Reconciliation failed for: %s", failed)
            sys.exit(1)
        return

    target = (
        datetime.strptime(args.date, "%Y-%m-%d").date()
        if args.date
        else (datetime.now(timezone.utc) - timedelta(days=1)).date()
    )
    result = rollup_day(target)
    sys.exit(0 if result["reconciled"] else 1)


if __name__ == "__main__":
    main()
