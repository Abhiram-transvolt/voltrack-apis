"""
Django management command to run the vehicle alert monitoring service.
Usage: python manage.py run_alert_service --token YOUR_AUTH_TOKEN
"""

import os
import signal
import sys
from django.core.management.base import BaseCommand
from livetracker.alertService.alert import alertService


class Command(BaseCommand):
    help = (
        "Runs the vehicle alert monitoring service that fetches data every 60 seconds"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--token",
            type=str,
            help="Authorization token for API authentication",
            default=os.environ.get("ALERT_SERVICE_TOKEN", ""),
        )

    def handle(self, *args, **options):
        auth_token = options["token"]

        if not auth_token:
            self.stdout.write(
                self.style.ERROR(
                    "No auth token provided. Use --token or set ALERT_SERVICE_TOKEN environment variable."
                )
            )
            return

        self.stdout.write(self.style.SUCCESS("Starting alert monitoring service..."))
        self.stdout.write(f"API URL: https://signo.transvolt.org/api/vehicledata/")
        self.stdout.write(f"Interval: 60 seconds")
        self.stdout.write(self.style.WARNING("Press Ctrl+C to stop"))

        # Initialize and start the alert service
        service = alertService(auth_token)

        # Handle graceful shutdown
        def signal_handler(sig, frame):
            self.stdout.write(self.style.WARNING("\nStopping alert service..."))
            service.stop_monitoring()
            self.stdout.write(self.style.SUCCESS("Alert service stopped successfully"))
            sys.exit(0)

        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)

        # Start monitoring
        service.start_monitoring()

        # Keep the main thread alive
        try:
            while service.is_running:
                signal.pause()
        except KeyboardInterrupt:
            service.stop_monitoring()
            self.stdout.write(self.style.SUCCESS("Alert service stopped"))
