"""
Creates the initial admin login on first startup, if it doesn't exist yet.

Run automatically on every container start (see the Dockerfile), but safe to
run every time: it only CREATES the account when the username is missing. If
the account already exists — including after someone has changed its
password through the admin UI — this does nothing. It never resets a
password back to the default, which is what would happen with an upsert
instead of a plain get-or-create.

Credentials come from the environment, defaulting to what the deployment
originally asked for (admin / adminuser123) so it works with no config at
all, but overridable per-environment for anyone who wants a stronger initial
password without touching this file.
"""

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create the initial admin superuser if it doesn't already exist."

    def handle(self, *args, **options):
        username = os.environ.get("DJANGO_ADMIN_USERNAME", "admin")
        password = os.environ.get("DJANGO_ADMIN_PASSWORD", "adminuser123")
        email = os.environ.get("DJANGO_ADMIN_EMAIL", "")

        User = get_user_model()

        if User.objects.filter(username=username).exists():
            self.stdout.write(f"Superuser '{username}' already exists, leaving it as is.")
            return

        User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.WARNING(
            f"Created initial superuser '{username}' with the configured default password. "
            f"Change it (or set DJANGO_ADMIN_PASSWORD before first startup) before relying on this."
        ))
