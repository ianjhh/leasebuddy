# backend/app/api/routes/config.py

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import settings
from app.services.demo import SAMPLE_LEASE_FILENAME, SAMPLE_LEASE_ID, SAMPLE_LEASE_PATH

router = APIRouter()


@router.get("/config")
async def get_config() -> dict[str, Any]:
    """What this server accepts, so the frontend shows the right limits.

    It is also the frontend's first call, which wakes a sleeping free-tier host.
    """
    return {
        "demo": settings.DEMO_MODE,
        "max_upload_bytes": settings.max_upload_bytes,
        "max_pages": settings.DEMO_MAX_PAGES if settings.DEMO_MODE else None,
        "accepts_images": not settings.DEMO_MODE,
        "retention_minutes": settings.DEMO_LEASE_TTL_MINUTES if settings.DEMO_MODE else None,
        "sample_lease_id": str(SAMPLE_LEASE_ID) if settings.DEMO_MODE else None,
        "max_question_chars": settings.MAX_QUESTION_CHARS,
    }


@router.get("/sample-lease.pdf")
async def get_sample_lease() -> FileResponse:
    if not settings.DEMO_MODE:
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(
        SAMPLE_LEASE_PATH,
        media_type="application/pdf",
        filename=SAMPLE_LEASE_FILENAME,
        content_disposition_type="inline",
    )
