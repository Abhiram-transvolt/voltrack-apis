from __future__ import annotations

import os
from celery import Celery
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

@app.task(bind=True)
def debug_task(self):
    print(f"Request: {self.request!r}")

    count = CalculatedTrip.objects.filter(log_date__gte=start_date, log_date__lte=today).count()
    return {"start_date": start_date.isoformat(), "end_date": today.isoformat(), "days": days, "trip_count": count}
