from fastapi import FastAPI
from apis import router

app = FastAPI(
    title="Voltrack APIs",
    version="1.0.0"
)
app.include_router(router, prefix="/api/v1")

@app.get("/")
def health_check():
    return {"status": "ok", "message": "FastAPI is running"}
