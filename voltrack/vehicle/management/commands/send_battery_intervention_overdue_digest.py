from django.core.management.base import BaseCommand
from django.utils import timezone

from email_service.services.emailservice import cns_email_service
from vehicle.service.intervention_rules import overdue_logs


class Command(BaseCommand):
    help = (
        "Email the cumulative list of battery interventions that are past their target "
        "closure date and not yet resolved or closed (one email per project / depot)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Print what would be sent, per project / depot, without sending any email.",
        )

    def handle(self, *args, **options):
        today = timezone.localdate()
        logs = list(overdue_logs(today))

        if not logs:
            self.stdout.write(self.style.SUCCESS("No overdue battery interventions."))
            return

        if options["dry_run"]:
            groups = {}
            for log in logs:
                key = (log.depot or "UNKNOWN", log.project_depot or "")
                groups.setdefault(key, []).append(log)
            self.stdout.write(f"{len(logs)} overdue intervention(s) as of {today}:")
            for (project, depot), group in sorted(groups.items()):
                oldest = min(l.target_closure_date for l in group)
                self.stdout.write(
                    f"  {project}{' / ' + depot if depot else ''}: {len(group)} issue(s), "
                    f"oldest target {oldest} ({(today - oldest).days} days overdue)"
                )
            return

        result = cns_email_service.send_battery_intervention_overdue_digest(logs, today=today)
        if result.get("success"):
            self.stdout.write(self.style.SUCCESS(f"Overdue digest sent for {len(logs)} intervention(s)."))
        else:
            self.stdout.write(self.style.ERROR(f"Overdue digest failed: {result.get('error', 'Unknown error')}"))
