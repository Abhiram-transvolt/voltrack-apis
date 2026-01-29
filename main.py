from fastapi import FastAPI
from apis import router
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

@app.get("/")
def health_check():
    return {"status": "ok", "message": "FastAPI is running"}
