"""
Management command to test webhook connection and configuration.
"""

from django.core.management.base import BaseCommand
from django.conf import settings
from livetracker.alertService.webhook_service import get_webhook_service
from livetracker.alertService.event_mapping import EventMapping


class Command(BaseCommand):
    help = "Test webhook connection and display configuration"

    def add_arguments(self, parser):
        parser.add_argument(
            "--test-post",
            action="store_true",
            help="Send a test alert to the webhook endpoint",
        )
        parser.add_argument(
            "--list-events",
            action="store_true",
            help="List all mapped event types",
        )

    def handle(self, *args, **options):
        service = get_webhook_service()

        self.stdout.write(self.style.SUCCESS("\n=== Webhook Configuration ==="))
        self.stdout.write(f"URL: {service.url}")
        self.stdout.write(f"Enabled: {service.enabled}")
        self.stdout.write(f"API Key Configured: {'Yes' if service.api_key else 'No'}")
        self.stdout.write(f"Timeout: {service.timeout}s")
        self.stdout.write(f"Retry Count: {service.retry_count}")
        self.stdout.write(f"Vendor Name: {service.vendor_name}")

        # List all mapped events
        if options["list_events"]:
            self.stdout.write(self.style.SUCCESS("\n=== Mapped Events ==="))
            for alert_type, event_data in EventMapping.EVENT_CATALOG.items():
                self.stdout.write(
                    f"\n{event_data['event_id']}: {event_data['event_name']}"
                )
                self.stdout.write(f"  Alert Type: {alert_type}")
                self.stdout.write(f"  Description: {event_data['event_description']}")
                self.stdout.write(f"  Severity: {event_data['severity']}")

        # Test webhook connection
        if options["test_post"]:
            self.stdout.write(self.style.SUCCESS("\n=== Testing Webhook Connection ==="))

            if not service.enabled:
                self.stdout.write(
                    self.style.ERROR("Webhook is disabled in settings. Enable WEBHOOK_ENABLED=true")
                )
                return

            if not service.api_key:
                self.stdout.write(
                    self.style.ERROR("Webhook API key not configured. Set WEBHOOK_API_KEY in settings.")
                )
                return

            self.stdout.write("Sending test alert...")
            success = service.test_connection()

            if success:
                self.stdout.write(
                    self.style.SUCCESS("✓ Webhook test successful!")
                )
            else:
                self.stdout.write(
                    self.style.ERROR("✗ Webhook test failed. Check logs for details.")
                )

        # Display configuration instructions
        if not options["test_post"] and not options["list_events"]:
            self.stdout.write(self.style.SUCCESS("\n=== Configuration Instructions ==="))
            self.stdout.write("\nAdd to your .env file:")
            self.stdout.write("  WEBHOOK_URL=https://webhooks.transvolt.org/api/v1/events")
            self.stdout.write("  WEBHOOK_API_KEY=your_api_key_here")
            self.stdout.write("  WEBHOOK_ENABLED=true")
            self.stdout.write("\nOptional settings:")
            self.stdout.write("  WEBHOOK_TIMEOUT=10")
            self.stdout.write("  WEBHOOK_RETRY_COUNT=3")
            self.stdout.write("\nUsage:")
            self.stdout.write("  python manage.py test_webhook --list-events")
            self.stdout.write("  python manage.py test_webhook --test-post")
