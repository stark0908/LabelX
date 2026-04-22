"""
main.py — FastAPI application entrypoint.
Serves the HTML/CSS/JS UI as static files and mounts all API routers.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from config import settings
from providers.db.postgres import PostgresProvider

# Shared DB connection pool (used via dependencies.get_db)
db_provider = PostgresProvider(settings.database_url)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Connect DB on startup, disconnect on shutdown."""
    await db_provider.connect()
    print("[App] Database connected")
    yield
    await db_provider.disconnect()
    print("[App] Database disconnected")


app = FastAPI(
    title="Auto Annotation API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── API Routers ───────────────────────────────────────────────────────────────
from api.videos import router as videos_router
from api.annotations import router as annotations_router
from api.jobs import router as jobs_router

app.include_router(videos_router)
app.include_router(annotations_router)
app.include_router(jobs_router)

# ── Static files (HTML/CSS/JS UI) ────────────────────────────────────────────
UI_DIR = Path(__file__).parent / "ui"

app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_ui():
    """Serve the single-page HTML UI."""
    return FileResponse(str(UI_DIR / "index.html"))


@app.get("/health")
async def health():
    return {"status": "ok"}
