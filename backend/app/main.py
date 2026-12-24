# backend/app/main.py

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.middleware import (
    RequestLoggingMiddleware,
    RequestSizeLimitMiddleware,
    SimpleRateLimitMiddleware,
)
from app.api.routes import chat, config, feedback, health, upload
from app.config import settings
from app.db.migrate import migrate
from app.db.session import engine
from app.services import demo

logger = logging.getLogger(__name__)

# Uvicorn only sets up its own loggers. Without this, the app's are silent.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """
    The lifespan context manager.
    Code before the 'yield' runs when the application STARTS UP.
    Code after the 'yield' runs when the application SHUTS DOWN.
    """
    # ── Startup ──────────────────────────────────────────────────────────
    logger.info("Starting up LeaseBuddy backend...")

    await migrate()
    logger.info("Database schema is up to date.")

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
app.include_router(feedback.router, prefix="/api", tags=["Feedback"])
app.include_router(upload.router, prefix="/api/leases", tags=["Upload"])
app.include_router(chat.router, tags=["Chat"])

@app.get("/")
async def root() -> dict[str, str]:
    """A simple default route just to show the server is alive."""
    return {"message": "Welcome to the LeaseBuddy API!"}
