"""
Partition Maintenance for tmpl_api_usage_log

Two jobs, run together nightly, after the rollup:

  1. Create partitions ahead of need. tmpl_api_usage_log is RANGE partitioned
     by day; an INSERT whose requested_at falls outside every existing
     partition FAILS outright, it is not routed anywhere. Running ahead by
     14 days means a missed maintenance run for up to two weeks straight
     still can't cause a write failure.

  2. Drop partitions past the retention window (default 15 days) — but ONLY
     for a day tmpl_api_usage_rollup_log confirms was actually rolled up.
     A day with zero real traffic correctly rolls up to zero summary rows,
     which must not look the same as a rollup that silently never ran; that
     is exactly what the rollup_log table (not summary row presence) is for.

Partition bounds are explicit UTC instants, matching the existing partitions'
actual bounds (confirmed via pg_get_expr: they sit at UTC midnight, displayed
in the session's Asia/Kolkata timezone as 05:30). Naming stays consistent
with what already exists: tmpl_api_usage_log_YYYY_MM_DD, where the date is
the partition's UTC start day.

Usage
-----
    python partition_maintenance.py                  # ensure + drop, defaults
    python partition_maintenance.py --ahead-days 21
    python partition_maintenance.py --retain-days 30
    python partition_maintenance.py --dry-run         # log what would happen, change nothing
"""

import sys
import argparse
import logging
from datetime import date, timedelta

from sqlalchemy import create_engine, text

sys.path.insert(0, __file__.rsplit("\\", 1)[0] if "\\" in __file__ else ".")
from api_auth_service import DATABASE_URL

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

PARTITION_PREFIX = "tmpl_api_usage_log_"


def _partition_name(day: date) -> str:
    return f"{PARTITION_PREFIX}{day.strftime('%Y_%m_%d')}"


def _existing_partitions(conn) -> set:
    rows = conn.execute(text("""
        SELECT c.relname
        FROM pg_class p
        JOIN pg_inherits i ON i.inhparent = p.oid
        JOIN pg_class c ON c.oid = i.inhrelid
        WHERE p.relname = 'tmpl_api_usage_log'
    """)).fetchall()
    return {r.relname for r in rows}


def ensure_partitions_ahead(ahead_days: int = 14, dry_run: bool = False) -> int:
    """Create any missing partition for today through today + ahead_days."""
    today = date.today()
    created = 0

    with engine.begin() as conn:
        existing = _existing_partitions(conn)

        for offset in range(ahead_days + 1):
            day = today + timedelta(days=offset)
            name = _partition_name(day)
            if name in existing:
                continue

            next_day = day + timedelta(days=1)
            ddl = text(f"""
                CREATE TABLE IF NOT EXISTS {name} PARTITION OF tmpl_api_usage_log
                FOR VALUES FROM ('{day.isoformat()} 00:00:00+00')
                         TO   ('{next_day.isoformat()} 00:00:00+00')
            """)
            if dry_run:
                logger.info("[dry-run] would create partition %s (%s)", name, day)
            else:
                conn.execute(ddl)
                logger.info("Created partition %s (%s)", name, day)
            created += 1

    if created == 0:
        logger.info("Partitions already cover the next %d day(s), nothing to create", ahead_days)
    return created


def drop_expired_partitions(retain_days: int = 15, dry_run: bool = False) -> int:
    """
    Drop partitions whose UTC day is older than retain_days — only when
    tmpl_api_usage_rollup_log confirms that day was rolled up.
    """
    cutoff = date.today() - timedelta(days=retain_days)
    dropped = 0

    with engine.begin() as conn:
        existing = _existing_partitions(conn)
        rolled_up = {
            r.usage_date for r in conn.execute(
                text("SELECT usage_date FROM tmpl_api_usage_rollup_log")
            ).fetchall()
        }

        for name in sorted(existing):
            if not name.startswith(PARTITION_PREFIX):
                continue
            try:
                day = date.fromisoformat(name[len(PARTITION_PREFIX):].replace("_", "-"))
            except ValueError:
                logger.warning("Partition %s doesn't match the expected naming pattern, skipping", name)
                continue

            if day >= cutoff:
                continue  # still within the retention window

            if day not in rolled_up:
                logger.warning(
                    "Refusing to drop %s (%s): no confirmed rollup for that day. "
                    "Run usage_rollup.py --date %s first.",
                    name, day, day
                )
                continue

            if dry_run:
                logger.info("[dry-run] would drop partition %s (%s, rolled up)", name, day)
            else:
                conn.execute(text(f"DROP TABLE {name}"))
                logger.info("Dropped partition %s (%s)", name, day)
            dropped += 1

    if dropped == 0:
        logger.info("No partitions older than %d day(s) with a confirmed rollup", retain_days)
    return dropped


def check_runway(min_days: int = 3) -> int:
    """Days of partition coverage remaining past today. Used by /health too."""
    with engine.connect() as conn:
        existing = _existing_partitions(conn)
    if not existing:
        return 0
    latest = max(
        date.fromisoformat(n[len(PARTITION_PREFIX):].replace("_", "-"))
        for n in existing if n.startswith(PARTITION_PREFIX)
    )
    return (latest - date.today()).days


def main():
    parser = argparse.ArgumentParser(description="Create and retire tmpl_api_usage_log partitions.")
    parser.add_argument("--ahead-days", type=int, default=14)
    parser.add_argument("--retain-days", type=int, default=15)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    ensure_partitions_ahead(args.ahead_days, args.dry_run)
    drop_expired_partitions(args.retain_days, args.dry_run)


if __name__ == "__main__":
    main()
