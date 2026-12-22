from __future__ import annotations

import os
from celery import Celery
from celery.signals import task_prerun, worker_process_init
from django.conf import settings
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "voltrack.settings")

app = Celery("voltrack")

# Load config from Django settings with CELERY_ prefix
app.config_from_object("django.conf:settings", namespace="CELERY")

# Auto-discover tasks from installed apps
app.autodiscover_tasks()

# Beat schedule: run month recompute daily at 05:00 local time
app.conf.beat_schedule = {
    "recompute-month-cache-daily": {
        "task": "mis.tasks.recompute_month_cache_task",
        "schedule": crontab(hour=5, minute=0),
        "options": {"queue": "default"},
    },
}

def _load_onboarded_projects(force=False):
    """Projects added from the Onboard Project screen live in the database; a worker has to load them
    itself (web processes do it in ProjectRegistryMiddleware), or export jobs for those projects fail."""
    from dashboard.services.project_onboarding import refresh_projects
    refresh_projects(force=force)


@worker_process_init.connect
def _on_worker_start(**_kwargs):
    _load_onboarded_projects(force=True)


@task_prerun.connect
def _before_task(**_kwargs):
    _load_onboarded_projects(force=True)    # one small query, so a just-added project is never missed


@app.task(bind=True)
def debug_task(self):
    print(f"Request: {self.request!r}")

    count = CalculatedTrip.objects.filter(log_date__gte=start_date, log_date__lte=today).count()
    return {"start_date": start_date.isoformat(), "end_date": today.isoformat(), "days": days, "trip_count": count}
