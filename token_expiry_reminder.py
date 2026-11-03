"""
Daily API-key expiry reminders via CNS

Finds API keys in tmpl_api_auth whose `ttl` falls within the next N days and
asks CNS (notifications.transvolt.org) to email a reminder with a "Refresh
token" button that opens that key's page in the embedded admin panel.

CNS decides whether an email is due (7, 3, 2 or 1 days left) and never sends
the same reminder twice, so this job keeps no state and is safe to re-run or
retry. The key itself is never sent: only the account name, the expiry and the
admin page URL (built from the row id, never the access key).

Configuration (environment)
---------------------------
    VOLTRACK_PROD_DB_URL            Postgres URL (same as the API)
    CNS_ACCESS_KEY                  CNS access key with the Email service enabled
    TOKEN_EXPIRY_REFRESH_BASE_URL   Public base URL of this service, e.g.
                                    https://voltrack-api.transvolt.in
                                    (https only, on a domain CNS allows; plain
                                    http is accepted only for localhost/127.0.0.1)
    CNS_BASE_URL                    default https://notifications.transvolt.org
    TOKEN_EXPIRY_SYSTEM_NAME        default "Voltrack APIs"

Usage
-----
    python token_expiry_reminder.py              # remind for keys expiring within 7 days
    python token_expiry_reminder.py --days 14
    python token_expiry_reminder.py --dry-run    # list what would be sent, send nothing

Each reminder is retried a few times on network errors and CNS 5xx/429 (CNS
never sends twice, so retrying is harmless). Exit code is 1 if any reminder
still could not be sent, which the ECS task-failure alert (when configured)
reports; EventBridge Scheduler itself does not re-run a task that started and
then failed.
"""

import os
import sys
import argparse
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("token_expiry_reminder")

DEFAULT_CNS_BASE_URL = "https://notifications.transvolt.org"
DEFAULT_SYSTEM_NAME = "Voltrack APIs"
DEFAULT_WINDOW_DAYS = 7
REQUEST_TIMEOUT_SECONDS = 10
DB_CONNECT_TIMEOUT_SECONDS = 10
# Pause before each retry of a transient failure (so 1 try + len(...) retries).
RETRY_DELAYS_SECONDS = (5, 20, 60)
ADMIN_PAGE_PATH = "/admin/access_control/apiauth/{id}/change/"

# Statuses CNS returns with HTTP 200 that mean "nothing for us to fix".
OK_STATUSES = {"sent", "already_sent", "not_a_reminder_day", "expired"}

EXPIRING_KEYS_SQL = text("""
    SELECT id, username, ttl
    FROM tmpl_api_auth
    WHERE ttl > :now AND ttl <= :until
    ORDER BY ttl
""")


class ConfigError(Exception):
    pass


class PermanentError(RuntimeError):
    """CNS rejected the request in a way retrying cannot fix (4xx, unknown status)."""


def validate_refresh_base_url(value: str) -> str:
    """https only; http allowed just for localhost testing. Returns it without a trailing slash."""
    parsed = urlparse(value or "")
    local = parsed.hostname in ("localhost", "127.0.0.1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ConfigError("TOKEN_EXPIRY_REFRESH_BASE_URL must be an https URL (http only for localhost).")
    if not parsed.hostname:
        raise ConfigError("TOKEN_EXPIRY_REFRESH_BASE_URL has no host.")
    return value.rstrip("/")


def find_expiring_keys(engine, days: int, now: datetime = None) -> List[Dict]:
    now = now or datetime.now(timezone.utc)
    with engine.connect() as conn:
        rows = conn.execute(EXPIRING_KEYS_SQL, {"now": now, "until": now + timedelta(days=days)}).all()
    return [{"id": r.id, "username": r.username, "ttl": r.ttl} for r in rows]


def build_payload(key: Dict, system_name: str, refresh_base_url: str) -> Dict:
    ttl = key["ttl"]
    if ttl.tzinfo is None:  # same rule the API uses when authenticating: naive = UTC
        ttl = ttl.replace(tzinfo=timezone.utc)
    return {
        "system": system_name,
        "username": key["username"],
        "expires_at": ttl.isoformat(),
        "refresh_url": refresh_base_url + ADMIN_PAGE_PATH.format(id=key["id"]),
    }


def send_reminder(session, cns_base_url: str, access_key: str, payload: Dict) -> str:
    """POST one reminder. Returns CNS's status; raises on any failure."""
    resp = session.post(
        f"{cns_base_url.rstrip('/')}/api/notifications/token-expiry/",
        headers={"X-Access-Key": access_key},
        json=payload,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if resp.status_code != 200:
        # CNS puts what to fix in `details`; the access key is never in the body.
        msg = f"CNS returned {resp.status_code}: {resp.text[:300]}"
        if resp.status_code < 500 and resp.status_code != 429:
            raise PermanentError(msg)
        raise RuntimeError(msg)
    status = resp.json().get("status")
    if status not in OK_STATUSES:
        raise PermanentError(f"Unexpected CNS status {status!r}: {resp.text[:300]}")
    return status


def send_with_retry(session, cns_base_url: str, access_key: str, payload: Dict) -> str:
    """send_reminder, retried on transient failures (network, 5xx, 429)."""
    for delay in RETRY_DELAYS_SECONDS:
        try:
            return send_reminder(session, cns_base_url, access_key, payload)
        except PermanentError:
            raise
        except Exception as e:
            logger.warning("Reminder for '%s' failed (%s); retrying in %ss", payload["username"], e, delay)
            time.sleep(delay)
    return send_reminder(session, cns_base_url, access_key, payload)


def run(days: int = DEFAULT_WINDOW_DAYS, dry_run: bool = False, engine=None, session=None) -> Dict[str, int]:
    refresh_base_url = validate_refresh_base_url(os.getenv("TOKEN_EXPIRY_REFRESH_BASE_URL", ""))
    cns_base_url = os.getenv("CNS_BASE_URL", DEFAULT_CNS_BASE_URL)
    system_name = os.getenv("TOKEN_EXPIRY_SYSTEM_NAME", DEFAULT_SYSTEM_NAME)
    access_key = os.getenv("CNS_ACCESS_KEY")
    if not access_key and not dry_run:
        raise ConfigError("CNS_ACCESS_KEY is not set.")

    if engine is None:
        db_url = os.getenv("VOLTRACK_PROD_DB_URL")
        if not db_url:
            raise ConfigError("VOLTRACK_PROD_DB_URL is not set.")
        engine = create_engine(
            db_url, pool_pre_ping=True, connect_args={"connect_timeout": DB_CONNECT_TIMEOUT_SECONDS}
        )
    session = session or requests.Session()

    keys = find_expiring_keys(engine, days)
    logger.info("%d API key(s) expire within %d day(s)", len(keys), days)

    counts: Dict[str, int] = {"failed": 0}
    for key in keys:
        payload = build_payload(key, system_name, refresh_base_url)
        if dry_run:
            logger.info("[dry-run] would remind: %s", payload)
            counts["dry_run"] = counts.get("dry_run", 0) + 1
            continue
        try:
            status = send_with_retry(session, cns_base_url, access_key, payload)
        except Exception as e:
            counts["failed"] += 1
            logger.error("Reminder failed for '%s' (key id %s): %s", key["username"], key["id"], e)
            continue
        counts[status] = counts.get(status, 0) + 1
        logger.info("'%s' (key id %s) expires %s -> %s", key["username"], key["id"], payload["expires_at"], status)

    logger.info("Done: %s", counts)
    return counts


def main():
    parser = argparse.ArgumentParser(description="Send CNS reminders for API keys that are about to expire.")
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS,
                        help=f"Remind for keys expiring within this many days (default {DEFAULT_WINDOW_DAYS}).")
    parser.add_argument("--dry-run", action="store_true", help="List what would be sent; send nothing.")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be at least 1")

    try:
        counts = run(days=args.days, dry_run=args.dry_run)
    except ConfigError as e:
        logger.error("Configuration error: %s", e)
        sys.exit(2)
    sys.exit(1 if counts["failed"] else 0)


if __name__ == "__main__":
    main()
