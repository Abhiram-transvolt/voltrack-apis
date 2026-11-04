import logging
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

logger = logging.getLogger(__name__)


# An APScheduler instance is started in every process that loads the app (each web worker and
# container), so a cron job fires once per process: with 6 of them an email job sent 6 identical
# mails. Email jobs take this shared (Redis) once-a-day lock so only the first process runs them.
_ONCE_LOCK_SECONDS = 26 * 60 * 60


def _run_once_per_day(name, work):
    """Run ``work()`` only if no other process has run job ``name`` today.

    The lock is released again when ``work`` raises, so a failed run can be retried. If the cache
    is unreachable the job runs anyway (a possible duplicate is better than a missed reminder).
    """
    key = f"scheduler_once:{name}:{timezone.localdate().isoformat()}"
    try:
        acquired = cache.add(key, timezone.now().isoformat(), _ONCE_LOCK_SECONDS)
    except Exception as exc:
        logger.error(f"[Scheduler] {name}: could not take the once-a-day lock ({exc}); running anyway, so duplicate emails are possible until the cache is back")
        acquired = True
    if not acquired:
        logger.info(f"[Scheduler] {name}: already ran today in another process; skipping")
        return False
    try:
        work()
    except Exception:
        try:
            cache.delete(key)
        except Exception:
            pass
        raise
    return True


def cleanup_logs_job():
    logger.info(f"[Scheduler] Cleanup started at {timezone.now()}")

    call_command("cleanup_action_logs", days=30)

    logger.info(f"[Scheduler] Cleanup finished at {timezone.now()}")


def cleanup_notifications_job():
    """Clear notifications older than 7 days from every user's notification list."""
    logger.info(f"[Scheduler] Notification cleanup started at {timezone.now()}")
    try:
        call_command("cleanup_notifications", days=7)
        logger.info(f"[Scheduler] Notification cleanup finished at {timezone.now()}")
    except Exception as exc:
        logger.error(f"[Scheduler] Notification cleanup failed: {exc}")


def refresh_dashboard_cache_job():
    """Run the dashboard KPI cache refresh every 2 hours.

    Uses the management command so output/error handling is consistent
    with the manual `manage.py refresh_dashboard_cache` call.
    The service itself follows a stale-while-refresh pattern, so the old
    cached values stay live until the new ones are fully built.
    """
    logger.info(f"[Scheduler] Dashboard cache refresh started at {timezone.now()}")
    try:
        call_command("refresh_dashboard_cache")
        logger.info(f"[Scheduler] Dashboard cache refresh finished at {timezone.now()}")
    except Exception as exc:
        logger.error(f"[Scheduler] Dashboard cache refresh failed: {exc}")


def battery_intervention_due_date_reminder_job():
    logger.info(f"[Scheduler] Battery intervention due-date reminder started at {timezone.now()}")
    try:
        if _run_once_per_day(
            "battery_intervention_due_date_reminder",
            lambda: call_command("send_battery_intervention_due_date_reminder"),
        ):
            logger.info(f"[Scheduler] Battery intervention due-date reminder finished at {timezone.now()}")
    except Exception as exc:
        logger.error(f"[Scheduler] Battery intervention due-date reminder failed: {exc}")


def battery_intervention_overdue_digest_job():
    logger.info(f"[Scheduler] Battery intervention overdue digest started at {timezone.now()}")
    try:
        if _run_once_per_day(
            "battery_intervention_overdue_digest",
            lambda: call_command("send_battery_intervention_overdue_digest"),
        ):
            logger.info(f"[Scheduler] Battery intervention overdue digest finished at {timezone.now()}")
    except Exception as exc:
        logger.error(f"[Scheduler] Battery intervention overdue digest failed: {exc}")


def generate_auto_battery_interventions_job():
    logger.info(f"[Scheduler] Auto battery intervention scan started at {timezone.now()}")
    try:
        if _run_once_per_day(
            "generate_auto_battery_interventions",
            lambda: call_command("generate_auto_battery_interventions"),
        ):
            logger.info(f"[Scheduler] Auto battery intervention scan finished at {timezone.now()}")
    except Exception as exc:
        logger.error(f"[Scheduler] Auto battery intervention scan failed: {exc}")


def refresh_timebox_snapshot_job():
    # Builds the Route Timebox page data in the background (takes several minutes).
    from livetracker.views import refresh_timebox_snapshot
    try:
        refresh_timebox_snapshot()
    except Exception as exc:
        logger.error(f"[Scheduler] Timebox snapshot refresh failed: {exc}")


def close_stale_resolved_interventions_job():
    logger.info(f"[Scheduler] Auto-close resolved interventions scan started at {timezone.now()}")
    try:
        call_command("close_stale_resolved_interventions")
        logger.info(f"[Scheduler] Auto-close resolved interventions scan finished at {timezone.now()}")
    except Exception as exc:
        logger.error(f"[Scheduler] Auto-close resolved interventions scan failed: {exc}")


def start():
    scheduler = BackgroundScheduler()

    # Daily log cleanup at 2:00 AM
    scheduler.add_job(cleanup_logs_job, "cron", hour=2, minute=0)
    # scheduler.add_job(cleanup_logs_job, "interval", minutes=1)

    # Daily: drop notifications older than 7 days.
    scheduler.add_job(
        cleanup_notifications_job,
        "cron",
        hour=2,
        minute=30,
        misfire_grace_time=600,
        max_instances=1,
        id="cleanup_notifications",
    )

    # Dashboard KPI cache refresh every 2 hours.
    scheduler.add_job(
        refresh_dashboard_cache_job,
        "interval",
        hours=2,
        misfire_grace_time=300,
        max_instances=1,
        id="dashboard_cache_refresh",
    )

    scheduler.add_job(
        battery_intervention_due_date_reminder_job,
        "cron",
        hour=8,
        minute=0,
        timezone=settings.TIME_ZONE,
        misfire_grace_time=600,
        max_instances=1,
        id="battery_intervention_due_date_reminder",
    )

    # Morning digest of interventions past their target closure date and still unresolved.
    scheduler.add_job(
        battery_intervention_overdue_digest_job,
        "cron",
        hour=8,
        minute=0,
        timezone=settings.TIME_ZONE,
        misfire_grace_time=600,
        max_instances=1,
        id="battery_intervention_overdue_digest",
    )

    # Runs after the MIS pipeline jobs (05:00 / 05:30) so yesterday's
    # telemetry has settled through the analytics pipeline first.
    scheduler.add_job(
        generate_auto_battery_interventions_job,
        "cron",
        hour=6,
        minute=0,
        timezone=settings.TIME_ZONE,
        misfire_grace_time=300,
        max_instances=1,
        id="generate_auto_battery_interventions",
    )

    # Runs shortly after the auto-generation job above, once a day.
    scheduler.add_job(
        close_stale_resolved_interventions_job,
        "cron",
        hour=6,
        minute=15,
        misfire_grace_time=300,
        max_instances=1,
        id="close_stale_resolved_interventions",
    )

    # Route Timebox snapshot every 5 minutes. A Redis lock in refresh_timebox_snapshot
    # keeps it to one build at a time across all processes running this scheduler.
    # First run 60s after start so short-lived manage.py commands exit first.
    scheduler.add_job(
        refresh_timebox_snapshot_job,
        "interval",
        minutes=5,
        next_run_time=timezone.now() + timedelta(seconds=60),
        coalesce=True,
        misfire_grace_time=300,
        max_instances=1,
        id="refresh_timebox_snapshot",
    )

    logger.info("[Scheduler] Started APScheduler")

    scheduler.start()