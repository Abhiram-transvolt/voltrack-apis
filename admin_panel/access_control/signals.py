"""
Cache invalidation for the FastAPI auth cache.

FastAPI caches validated tokens in Redis with no TTL (beyond a 24h backstop),
served until something invalidates them. This is that something.

Two mechanisms, matching what rate_limit_service.py on the FastAPI side reads:

  1. Direct delete — access_key is stored in plaintext (same column the
     FastAPI middleware queries), so the exact cache key for the row just
     changed can be computed and deleted immediately. Instant, precise.

  2. Version bump — authcfg:version is incremented on every change regardless.
     Every cached record on the FastAPI side is stamped with the version it
     was built from; a stale stamp makes it read as a miss on the next
     request. This is the backstop for anything that bypasses signal #1 — a
     bulk update, a direct SQL edit, a management command.

Both fire on every save and delete. Bulk operations (QuerySet.update(),
delete()) do NOT trigger Django signals per-instance, so the version bump is
the only thing that catches those — one more reason it always fires alongside
the direct delete, not only when the direct delete can't be computed.
"""

import os
import hashlib
import logging

from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

from .models import ApiAuth

logger = logging.getLogger(__name__)

_redis_client = None


def _get_redis():
    """
    Lazy, cached Redis connection. Import is local so `manage.py` subcommands
    that never touch a token (migrate, shell, etc.) don't require redis-py or
    a reachable Redis at import time.
    """
    global _redis_client
    if _redis_client is None:
        import redis
        _redis_client = redis.Redis(
            host=os.environ.get("REDIS_HOST", "localhost"),
            port=int(os.environ.get("REDIS_PORT", "6379")),
            db=int(os.environ.get("REDIS_DB", "0")),
            password=os.environ.get("REDIS_PASSWORD") or None,
            decode_responses=True,
            socket_timeout=2,
            socket_connect_timeout=2,
        )
    return _redis_client


def _invalidate(access_key: str) -> None:
    """Delete the one cached record and bump the global version, best-effort."""
    if not access_key:
        return

    try:
        r = _get_redis()
        key_hash = hashlib.sha256(access_key.encode("utf-8")).hexdigest()
        r.delete(f"auth:key:{key_hash}")
        r.incr("authcfg:version")
    except Exception as e:
        # Never let a Redis outage block saving a token in the admin. The
        # 24h backstop TTL is what saves this specific case if it happens.
        logger.warning("Could not invalidate auth cache for a token change: %s", e)


@receiver(post_save, sender=ApiAuth)
def invalidate_on_save(sender, instance, **kwargs):
    _invalidate(instance.access_key)


@receiver(post_delete, sender=ApiAuth)
def invalidate_on_delete(sender, instance, **kwargs):
    _invalidate(instance.access_key)
