"""
Endpoint Registry Sync

Keeps tmpl_api_endpoint in step with the live FastAPI route table.

Run once at startup. Assigns each route in the running app a stable integer
code the first time it is seen, marks routes that disappeared as retired, and
never reuses a code, so a grant referencing one can never silently start
pointing at a different endpoint after a deploy.

The registry exists to serve two things downstream:
  - the Django admin's endpoint pickers, so grants are built against real
    routes instead of a hardcoded list that drifts,
  - request-time resolution of "which endpoint code is this", built once from
    this table into an in-process dict (see endpoint_resolver.py).
"""

import logging
from datetime import datetime, timezone
from typing import List, NamedTuple

from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class RouteInfo(NamedTuple):
    endpoint: str    # route template, e.g. "/api/v1/vehicle/{vehicle_id}"
    section: str     # first FastAPI tag
    method: str      # first HTTP method (each route/method pair usually one route in this app)


def collect_routes(app: FastAPI) -> List[RouteInfo]:
    """
    Enumerate every API route the app currently serves.

    Excludes health/docs routes, they carry no tag and are outside auth
    entirely, so they have no place in an access-control registry.
    """
    seen = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if not route.tags:
            continue  # "/", "/health" — untagged and outside auth
        section = route.tags[0]
        method = sorted(route.methods - {"HEAD", "OPTIONS"})[0]
        seen.append(RouteInfo(endpoint=route.path, section=section, method=method))
    return seen


def sync_registry(db: Session, live_routes: List[RouteInfo]) -> None:
    """
    Upsert live_routes into tmpl_api_endpoint.

    New endpoints get the next unused code. Endpoints no longer present are
    marked inactive, never deleted, retired_at is stamped, and the code stays
    reserved forever. Logs a one-line summary so a route change is never silent.
    """
    live_by_path = {r.endpoint: r for r in live_routes}

    existing = db.execute(text(
        "SELECT code, endpoint, section, method, active FROM tmpl_api_endpoint"
    )).fetchall()
    existing_by_path = {row.endpoint: row for row in existing}

    next_code = (max((row.code for row in existing), default=0)) + 1

    added, reactivated, retired, relabeled = [], [], [], []

    for path, info in live_by_path.items():
        row = existing_by_path.get(path)

        if row is None:
            db.execute(text("""
                INSERT INTO tmpl_api_endpoint (code, section, endpoint, method, active)
                VALUES (:code, :section, :endpoint, :method, TRUE)
            """), {"code": next_code, "section": info.section,
                    "endpoint": path, "method": info.method})
            added.append((next_code, path))
            next_code += 1
            continue

        # Same path, but its section or method changed (a route was retagged
        # or its HTTP method changed) — update in place, code is untouched.
        if row.section != info.section or row.method != info.method:
            db.execute(text("""
                UPDATE tmpl_api_endpoint SET section = :section, method = :method
                WHERE code = :code
            """), {"section": info.section, "method": info.method, "code": row.code})
            relabeled.append((row.code, path, row.section, info.section))

        if not row.active:
            db.execute(text("""
                UPDATE tmpl_api_endpoint SET active = TRUE, retired_at = NULL
                WHERE code = :code
            """), {"code": row.code})
            reactivated.append((row.code, path))

    for path, row in existing_by_path.items():
        if path not in live_by_path and row.active:
            db.execute(text("""
                UPDATE tmpl_api_endpoint SET active = FALSE, retired_at = :now
                WHERE code = :code
            """), {"now": datetime.now(timezone.utc), "code": row.code})
            retired.append((row.code, path))

    db.commit()

    if added or reactivated or retired or relabeled:
        logger.info(
            "Endpoint registry sync: %d added, %d reactivated, %d retired, %d relabeled",
            len(added), len(reactivated), len(retired), len(relabeled)
        )
        for code, path in added:
            logger.info("  + [%d] %s", code, path)
        for code, path in retired:
            logger.warning("  - [%d] %s (now inactive, code retired permanently)", code, path)
        for code, path, old, new in relabeled:
            logger.info("  ~ [%d] %s section %s -> %s", code, path, old, new)
    else:
        logger.info("Endpoint registry sync: no changes (%d routes)", len(live_by_path))
