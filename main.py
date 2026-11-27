import os
from dotenv import load_dotenv

# Load environment variables before any imports that depend on them
load_dotenv()

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from apis import router
from api_auth_service import AuthMiddleware
from redis_client import init_redis, close_redis, ping_redis
from usage_log_service import (
    init_usage_log, close_usage_log, check_partition_runway, stats as usage_log_stats
)
from endpoint_registry_service import collect_routes, sync_registry
from api_auth_service import SessionLocal
import endpoint_resolver
import auth_change_poller
from raw_parsed_unified_apis import router as raw_parsed_router
from batch_process_api import router as batch_router
from voltrack_job_apis.voltrack_job_service import router as job_router
from voltrack_job_apis.voltrack_processed_apis import router as processed_router
from voltrack_job_apis.voltrack_raw_db_apis import router as raw_db_router
from voltrack_job_apis.battery_voltage_apis import router as battery_router
from voltrack_job_apis.charging_sessions_apis import router as charging_router
from voltrack_job_apis.daily_soh_apis import router as soh_router
from voltrack_job_apis.high_temperature_apis import router as high_temp_router
from voltrack_job_apis.low_soc_sessions_apis import router as low_soc_router
from voltrack_job_apis.soc_discharge_apis import router as soc_router
from voltrack_job_apis.soc_jump_drop_apis import router as soc_jump_router
from voltrack_job_apis.temperature_differential_apis import router as temp_diff_router
from voltrack_job_apis.voltage_differential_apis import router as voltage_diff_router
from voltrack_job_apis.vehicle_master_api import router as vehicle_master_router
from voltrack_job_apis.speed_violations_summary_apis import router as speed_violations_router
from voltrack_job_apis.motor_temperature_apis import router as motor_temperature_router
from voltrack_job_apis.live_alerts_apis import router as live_alerts_router
from voltrack_job_apis.pack_voltage_differential_apis import router as pack_voltage_differential_router
from voltrack_job_apis.soc_differential_apis import router as soc_differential_router
from voltrack_job_apis.bms_stagnant_pack_sessions_apis import router as bms_stagnant_pack_sessions_router
from voltrack_job_apis.daily_bms_charging_session_apis import router as daily_bms_charging_session_router
from voltrack_job_apis.battery_intervention_log_apis import router as battery_intervention_log_router
import importlib
battery_passport_router = importlib.import_module("battery-passport-apis.battery_passport_api").router
from voltrack_raw_data_apis.geo_location_api import router as raw_data_location_router
from voltrack_raw_data_apis.bms_can_data_api import router as raw_data_bms_router

import logging

# Terminal logging policy: warnings and errors only by default, so real
# problems are easy to spot. Set LOG_LEVEL=INFO (or DEBUG) to see per-request
# detail such as executed queries and timings.
LOG_LEVEL = os.getenv("LOG_LEVEL", "WARNING").upper()


def configure_logging() -> None:
    root = logging.getLogger()
    root.setLevel(LOG_LEVEL)

    # Many API modules pin their own logger to INFO, which would bypass the
    # root level. Reset them so LOG_LEVEL controls everything in one place.
    for lg in list(logging.root.manager.loggerDict.values()):
        if isinstance(lg, logging.Logger) and lg.level != logging.NOTSET:
            lg.setLevel(logging.NOTSET)

    # Third-party chatter. uvicorn.access prints every request URL with its
    # query string; request history is already stored by the usage log.
    for name in ("uvicorn.access", "botocore", "boto3", "urllib3", "sqlalchemy.engine"):
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))


configure_logging()

logger = logging.getLogger(__name__)

APP_VERSION = "1.13.27"
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the Redis pool and the usage log writer, and drain both on exit."""
    await init_redis()
    await init_usage_log()

    # Warns while there is still time to act: the usage log table is
    # partitioned by day, and inserts fail once partitions run out.
    check_partition_runway()

    # Keep the endpoint registry in step with the routes this build actually
    # serves, so a route rename or removal is never silently invisible to it.
    db = SessionLocal()
    try:
        sync_registry(db, collect_routes(app))

        # Build the resolver middleware uses on every request, from whatever
        # the registry now holds (post-sync, so it reflects this exact build).
        from sqlalchemy import text
        rows = db.execute(text(
            "SELECT code, endpoint FROM tmpl_api_endpoint WHERE active"
        )).fetchall()
        endpoint_resolver.load([(r.code, r.endpoint) for r in rows])
    except Exception as e:
        logger.warning("Endpoint registry sync failed: %s", e)
    finally:
        db.close()

    # Background thread: catches any write to tmpl_api_auth the Django
    # admin's signal can't reach — a raw SQL edit (pgAdmin, psql, a script)
    # never goes through Django's ORM. Polls rather than using LISTEN/NOTIFY:
    # this connection goes through PgBouncer, whose pooling does not carry
    # NOTIFY delivery across sessions (confirmed directly, not assumed).
    auth_change_poller.start()

    yield

    auth_change_poller.stop()

    # Flush queued usage rows before dropping the Redis pool.
    await close_usage_log()
    await close_redis()


app = FastAPI(
    title="Voltrack APIs",
    version=APP_VERSION,
    lifespan=lifespan
)

# Add authentication middleware
app.add_middleware(
    AuthMiddleware,
    exclude_paths=["/", "/health", "/docs", "/redoc", "/openapi.json"]
)

app.include_router(router, prefix="/api/v1", tags=["Unified APIs"])
app.include_router(batch_router, prefix="/api/v1", tags=["Batch APIs"])
app.include_router(job_router, prefix="/api/v1/analytics", tags=["Analytics"])
app.include_router(processed_router, prefix="/api/v1/processed", tags=["Processed Data"])
app.include_router(raw_parsed_router, prefix="/api/v1/raw-parsed", tags=["Raw Parsed"])
app.include_router(raw_db_router, prefix="/api/v1/raw-db", tags=["Raw DB Data"])

app.include_router(battery_router, prefix="/api/v1/analytics", tags=["Battery Analytics"])
app.include_router(charging_router,prefix="/api/v1/analytics", tags=["Charging Sessions"])
app.include_router(soh_router,prefix="/api/v1/analytics",tags=["Battery SOH"])
app.include_router(high_temp_router,prefix="/api/v1/analytics",tags=["Temperature Analytics"])
app.include_router(low_soc_router, prefix="/api/v1/analytics", tags=["Low SOC Analytics"])
app.include_router(soc_router,prefix="/api/v1/analytics",tags=["SOC Discharge Analytics"])
app.include_router(soc_jump_router,prefix="/api/v1/analytics",tags=["SOC Anomaly Analytics"])
app.include_router(temp_diff_router, prefix="/api/v1/analytics", tags=["Thermal Analytics"])
app.include_router(voltage_diff_router, prefix="/api/v1/analytics", tags=["Voltage Analytics"])
app.include_router(vehicle_master_router,prefix="/api/v1",tags=["Vehicle Master"])
app.include_router(speed_violations_router,prefix="/api/v1/analytics",tags=["Speed Violations Summary"])
app.include_router(live_alerts_router, prefix="/api/v1/analytics", tags=["Live Alerts"])
app.include_router(motor_temperature_router,prefix="/api/v1/analytics",tags=["Motor Temperature Analytics"])
app.include_router(pack_voltage_differential_router, prefix="/api/v1/analytics", tags=["Pack Voltage Analytics"])
app.include_router(soc_differential_router, prefix="/api/v1/analytics", tags=["SOC Differential Analytics"])
app.include_router(bms_stagnant_pack_sessions_router, prefix="/api/v1/analytics", tags=["BMS Stagnant Pack Sessions"])
app.include_router(daily_bms_charging_session_router, prefix="/api/v1/analytics", tags=["Daily BMS Charging Session Analytics"])
app.include_router(battery_intervention_log_router, prefix="/api/v1", tags=["Battery Intervention Log"])
app.include_router(battery_passport_router, prefix="/api/v1", tags=["Battery Passport"])
app.include_router(raw_data_location_router, prefix="/api/v1", tags=["Raw Data Export"])
app.include_router(raw_data_bms_router, prefix="/api/v1", tags=["Raw Data Export"])

# Serve the Django admin panel at /admin from this same process, so starting
# the API also starts the admin. Added last so it sits in front of API-key
# auth (the admin has its own login). See admin_embed.py.
import admin_embed
admin_embed.install(app)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def health_check():
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Voltrack APIs</title>
<style>
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    padding: 60px 20px;
    text-align: center;
    color: #1f2937;
  }}
  h1 {{
    font-size: 1.6rem;
    margin: 0 0 24px 0;
  }}
  p {{
    margin: 6px 0;
    font-size: 1rem;
  }}
  .label {{
    color: #6b7280;
  }}
</style>
</head>
<body>
  <h1>Voltrack APIs</h1>
  <p><span class="label">Status:</span> OK</p>
  <p><span class="label">Version:</span> {APP_VERSION}</p>
  <p><span class="label">Environment:</span> {ENVIRONMENT}</p>
</body>
</html>""" 
    return HTMLResponse(content=html)


@app.get("/health", include_in_schema=False)
async def health_check_json():
    return {
        "status": "ok",
        "message": "FastAPI is running",
        "version": APP_VERSION,
        "environment": ENVIRONMENT,
        "redis": "connected" if await ping_redis() else "unavailable",
        "usage_log": usage_log_stats(),
        "auth_change_poller": auth_change_poller.stats(),
    }
