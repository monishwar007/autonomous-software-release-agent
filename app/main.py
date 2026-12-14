import os
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.routes.webhook import router as webhook_router
from app.utils.logger import logger

app = FastAPI(
    title="Autonomous Release Agent",
    description="AI-Powered DevOps Release Decision Engine (v3.0)",
    version="3.0.0",
)

allow_credentials = "*" not in settings.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(webhook_router, prefix="/webhook", tags=["Webhook"])


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "service": "Autonomous Release Agent", "version": "3.0.0"}


frontend_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend", "dist")
if os.path.isdir(frontend_dir):
    assets_dir = os.path.join(frontend_dir, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    async def serve_react(full_path: str):
        if full_path in ("api", "webhook") or full_path.startswith(("api/", "webhook/")):
            raise HTTPException(status_code=404, detail="Not Found")

        base_dir = os.path.realpath(frontend_dir)
        file_path = os.path.realpath(os.path.join(frontend_dir, full_path))
        if file_path != base_dir and not file_path.startswith(base_dir + os.sep):
            raise HTTPException(status_code=403, detail="Forbidden")
        if os.path.isfile(file_path):
            return FileResponse(file_path)

        index_path = os.path.join(base_dir, "index.html")
        if not os.path.isfile(index_path):
            raise HTTPException(status_code=404, detail="Frontend build not found")
        return FileResponse(index_path)


if __name__ == "__main__":
    import uvicorn
    logger.info("Starting Autonomous Release Agent v3.0...")
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
