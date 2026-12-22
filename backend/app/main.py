# backend/app/main.py

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

# Import all models so SQLAlchemy knows about them when we call create_all.
import app.models.lease
from app.api.middleware import (
    RequestLoggingMiddleware,
    RequestSizeLimitMiddleware,
    SimpleRateLimitMiddleware,
)
from app.api.routes import chat, config, health, upload
from app.config import settings
from app.db.session import engine
from app.models.base import Base
from app.services import demo

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    The lifespan context manager.
    Code before the 'yield' runs when the application STARTS UP.
    Code after the 'yield' runs when the application SHUTS DOWN.
    """
    # ── Startup ──────────────────────────────────────────────────────────
    logger.info("Starting up LeaseBuddy backend...")

    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables verified / created.")

    if settings.DEMO_MODE:
        await demo.clean_up_after_restart()
        # In the background, so the host sees the port open right away
        demo.run_in_background(demo.seed_sample_lease())

    # ── Application runs ─────────────────────────────────────────────────
    yield

    # ── Shutdown ─────────────────────────────────────────────────────────
    demo.cancel_background_tasks()
    await engine.dispose()
    logger.info("Shutting down LeaseBuddy backend... Connection pool closed.")

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="API for uploading leases and chatting with them via RAG",
    version="1.0.0",
    lifespan=lifespan
)

# ── Middleware ────────────────────────────────────────────────────────────────
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(RequestSizeLimitMiddleware)
app.add_middleware(SimpleRateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────────────────────────
app.include_router(health.router, prefix="/health", tags=["Health"])
app.include_router(config.router, prefix="/api", tags=["Config"])
app.include_router(upload.router, prefix="/api/leases", tags=["Upload"])
app.include_router(chat.router, tags=["Chat"])

@app.get("/")
async def root() -> dict:
    """A simple default route just to show the server is alive."""
    return {"message": "Welcome to the LeaseBuddy API!"}
