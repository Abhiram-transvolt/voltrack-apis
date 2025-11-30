from django.db import models
from django.contrib.auth.models import User

SEVERITY_CHOICES = [
    ("high", "High"),
    ("medium", "Medium"),
    ("normal", "Normal"),
]

ACTION_CHOICES = [
    ("ignored", "Ignored"),
    ("action", "Action Taken"),
]


class EventType(models.Model):
    """Master table for event types/definitions"""

    event_id = models.CharField(
        max_length=20, unique=True, primary_key=True, help_text="e.g., EVT-101, EVT-102"
    )
    event_name = models.CharField(max_length=100, help_text="Name of the event")
    event_description = models.TextField(help_text="Detailed description of the event")
    severity = models.CharField(
        max_length=10, choices=SEVERITY_CHOICES, default="normal"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Event Type"
        verbose_name_plural = "Event Types"
        ordering = ["event_id"]

    def __str__(self):
        return f"{self.event_id} - {self.event_name}"


class Event(models.Model):
    """Event instances - each occurrence of an event type"""

    event_type = models.ForeignKey(
        EventType, on_delete=models.CASCADE, related_name="events"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(
        default=True, help_text="Whether this event is currently active/visible"
    )

    class Meta:
        verbose_name = "Event"
        verbose_name_plural = "Events"
        ordering = ["-created_at"]

    def __str__(self):
        return (
            f"{self.event_type.event_id} - {self.created_at.strftime('%Y-%m-%d %H:%M')}"
        )

    @property
    def event_id(self):
        """Quick access to event_type's event_id"""
        return self.event_type.event_id

    @property
    def severity(self):
        """Quick access to event_type's severity"""
        return self.event_type.severity


class EventLog(models.Model):
    """Logs user actions on events"""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="logs")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES,
        help_text="User action: ignored or action taken",
    )
    timestamp = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(
        blank=True, null=True, help_text="Optional notes about the action"
    )

    class Meta:
        verbose_name = "Event Log"
        verbose_name_plural = "Event Logs"
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.event.event_type.event_id} - {self.user} - {self.action} at {self.timestamp.strftime('%Y-%m-%d %H:%M')}"
