from django.core.management.base import BaseCommand

from dashboard.services.dashboard_cache_service import (
    refresh_dashboard_cache,
    get_cached_dashboard_kpis,
)
from dashboard.services.project_onboarding import refresh_projects


class Command(BaseCommand):
    help = "Refresh dashboard KPI cache"

    def handle(self, *args, **options):
        refresh_projects(force=True)
        self.stdout.write("Refreshing dashboard KPI cache...")

        try:
            refresh_dashboard_cache()
            cached = get_cached_dashboard_kpis()

            if cached:
                updated_at = cached.get("last_updated", "unknown")
                stale = cached.get("stale_fields") or []
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Dashboard cache refreshed successfully. last_updated={updated_at}"
                    )
                )
                if stale:
                    # Values served from the previous refresh — the API returned
                    # nothing for these, so the old value was kept instead of N/A.
                    # Each is listed with the time it was actually fetched, which
                    # is what the dashboard shows as "* Last updated …".
                    stale_since = cached.get("stale_since") or {}
                    self.stdout.write(
                        self.style.WARNING(
                            f"{len(stale)} KPI(s) carried forward from previous refresh:"
                        )
                    )
                    for field in stale:
                        node = stale_since
                        for part in field.split("."):
                            node = (node or {}).get(part) if isinstance(node, dict) else None
                        self.stdout.write(
                            self.style.WARNING(
                                f"  - {field} (last updated {node or 'unknown'})"
                            )
                        )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        "Refresh completed but cache key 'dashboard:kpis' is empty."
                    )
                )
        except Exception as exc:
            self.stdout.write(self.style.ERROR(f"Dashboard cache refresh failed: {exc}"))
            raise
