from fastapi import FastAPI
from apis import router
from raw_parsed_unified_apis import router as raw_parsed_router
from batch_process_api import router as batch_router
from voltrack_job_apis.voltrack_job_service import router as job_router
from voltrack_job_apis.voltrack_processed_apis import router as processed_router
from voltrack_job_apis.voltrack_raw_db_apis import router as raw_db_router
from api_auth_service import AuthMiddleware

app = FastAPI(
    title="Voltrack APIs",
    version="1.0.0"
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

@app.get("/")
def health_check():
    return {"status": "ok", "message": "FastAPI is running"}
