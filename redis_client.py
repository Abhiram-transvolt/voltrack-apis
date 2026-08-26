"""
Redis Client Module

Manages a single shared async Redis connection pool for the application.

Redis is used as a read-through cache in front of Postgres for API key
authentication, and as the counter store for per-user rate limiting.
The pool is created on application startup and closed on shutdown.
"""

import os
import logging
from typing import Optional

import redis.asyncio as aioredis
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# ============================================================================
# Redis Configuration
# ============================================================================

REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = os.getenv("REDIS_PORT", "6379")
REDIS_DB = os.getenv("REDIS_DB", "0")
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD") or None

# Per-operation timeout. Kept tight: a hung Redis must never hold up an API
# request for long, the caller falls back to Postgres (auth) or fails open
# (rate limit).
SOCKET_TIMEOUT = float(os.getenv("REDIS_SOCKET_TIMEOUT", "0.25"))

# Connect timeout, deliberately looser than the operation timeout. Establishing
# the first connection is far slower than using a pooled one (measured at
# ~100ms cold versus ~3ms warm against a local container, and worse through
# Docker Desktop or a dual-stack localhost lookup). Sharing the tight
# per-operation budget here made cold connects time out spuriously and report a
# healthy Redis as unavailable. Connects are rare, so this costs nothing on the
# hot path.
CONNECT_TIMEOUT = float(os.getenv("REDIS_CONNECT_TIMEOUT", "2.0"))

MAX_CONNECTIONS = int(os.getenv("REDIS_MAX_CONNECTIONS", "50"))

_client: Optional[aioredis.Redis] = None


def get_redis() -> Optional[aioredis.Redis]:
    """
    Return the shared Redis client, or None if it was never initialised.

    Callers must treat None as "cache unavailable" and degrade gracefully.
    """
    return _client


async def init_redis() -> None:
    """
    Create the shared Redis connection pool.

    Connections are established lazily, so this never raises even when Redis
    is down. That is deliberate: a Redis outage must not stop the API booting.
    """
    global _client

    if _client is not None:
        return

    _client = aioredis.from_url(
        f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}",
        password=REDIS_PASSWORD,
        encoding="utf-8",
        decode_responses=True,
        socket_timeout=SOCKET_TIMEOUT,
        socket_connect_timeout=CONNECT_TIMEOUT,
        max_connections=MAX_CONNECTIONS,
        health_check_interval=30,
    )

    logger.info("Redis client initialised (%s:%s db=%s)", REDIS_HOST, REDIS_PORT, REDIS_DB)


async def close_redis() -> None:
    """Close the shared Redis connection pool."""
    global _client

    if _client is not None:
        try:
            await _client.aclose()
        except Exception as e:
            logger.warning("Error closing Redis client: %s", e)
        finally:
            _client = None


async def ping_redis() -> bool:
    """Return True if Redis is reachable. Used by the health endpoint."""
    if _client is None:
        return False
    try:
        return bool(await _client.ping())
    except Exception:
        return False
