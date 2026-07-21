from dotenv import load_dotenv

# Load environment variables before any imports that depend on them
load_dotenv()

from fastapi import FastAPI
from apis import router
from api_auth_service import AuthMiddleware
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
from voltrack_job_apis.daily_bms_charging_session_apis import router as daily_bms_charging_session_router

app = FastAPI(
    title="Voltrack APIs",
    version="1.13.27"
)

# Add authentication middleware
app.add_middleware(
    AuthMiddleware,
    exclude_paths=["/", "/docs", "/redoc", "/openapi.json"]
)

app.include_router(router, prefix="/api/v1")
app.include_router(batch_router, prefix="/api/v1")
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
app.include_router(daily_bms_charging_session_router, prefix="/api/v1/analytics", tags=["Daily BMS Charging Session Analytics"])


@app.get("/")
def health_check():
    return {"status": "ok", "message": "FastAPI is running"}
