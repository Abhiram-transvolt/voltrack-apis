"""
Signal handlers that keep the RBAC Redis cache consistent.

Invalidation rules:
  - UserProfile saved  → that user's cache entry is stale
  - GroupAccess saved  → all users in that group are stale
  - GroupAccess.projects or .pages M2M changed → same group invalidation
"""

from django.db.models.signals import post_save, m2m_changed
from django.dispatch import receiver
from django.core.cache import cache


def _invalidate_group_users(group):
    from dashboard.models.userProfiles import UserProfile
    user_ids = list(
        UserProfile.objects.filter(group=group).values_list("user_id", flat=True)
    )
    if user_ids:
        cache.delete_many([f"rbac:access:{uid}" for uid in user_ids])


@receiver(post_save, sender="dashboard.UserProfile")
def on_user_profile_save(sender, instance, **kwargs):
    cache.delete(f"rbac:access:{instance.user_id}")


@receiver(post_save, sender="dashboard.GroupAccess")
def on_group_access_save(sender, instance, **kwargs):
    _invalidate_group_users(instance.group)


def on_group_access_m2m_changed(sender, instance, **kwargs):
    """Connected to GroupAccess.projects.through and .pages.through in apps.py."""
    from dashboard.models import GroupAccess
    if isinstance(instance, GroupAccess):
        _invalidate_group_users(instance.group)
