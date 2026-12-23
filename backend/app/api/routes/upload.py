# backend/app/api/routes/upload.py

import json
import logging
import uuid
from functools import lru_cache
from typing import Any

import boto3
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse

from app.api.dependencies import get_db
from app.config import settings
from app.models.lease import LeaseDocument
from app.services import demo
from app.services.rate_limit import demo_quota_error

logger = logging.getLogger(__name__)

router = APIRouter()

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "tif", "tiff"}

# The rest of the metadata is for the pipeline, including the extracted text
PUBLIC_METADATA = {"file_size_bytes", "page_count", "error"}


@lru_cache
def aws_client(service: str) -> Any:
    """Created on first use, so the demo can start without any AWS settings."""
    return boto3.client(service)


def file_too_large() -> HTTPException:
    limit_mb = settings.max_upload_bytes // (1024 * 1024)
    return HTTPException(
        status_code=413, detail=f"File too large. Maximum size is {limit_mb}MB."
    )


def accepted(lease_id: uuid.UUID) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content={
            "lease_id": str(lease_id),
            "message": "File uploaded. Processing has started.",
            "status": "processing",
        },
    )


@router.post("/", status_code=202)
async def upload_lease(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db)
) -> JSONResponse:
    """Upload a lease document. Validates, stores in S3, and triggers async processing."""
    filename = file.filename or ""
    ext = filename.split(".")[-1].lower() if "." in filename else ""
    allowed = {"pdf"} if settings.DEMO_MODE else ALLOWED_EXTENSIONS
    if ext not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(allowed))}"
        )

    # Check Content-Length header before reading the full body
    content_length = file.size
    if content_length and content_length > settings.max_upload_bytes:
        raise file_too_large()

    contents = await file.read()

    if len(contents) > settings.max_upload_bytes:
        raise file_too_large()

    # Checked last, so a rejected file doesn't use up one of the visitor's uploads
    quota_error = await demo_quota_error(request, "upload")
    if quota_error:
        raise HTTPException(status_code=429, detail=quota_error)

    lease_id = uuid.uuid4()
    s3_key = f"uploads/{lease_id}.{ext}"

    metadata: dict[str, Any] = {"file_size_bytes": len(contents)}
    if settings.DEMO_MODE:
        metadata["demo_upload"] = True

    # Create DB record immediately
    lease = LeaseDocument(
        id=lease_id,
        filename=filename,
        s3_url=None if settings.DEMO_MODE else f"s3://{settings.S3_BUCKET_NAME}/{s3_key}",
        status="processing",
        metadata_=metadata,
    )
    db.add(lease)
    await db.commit()

    if settings.DEMO_MODE:
        demo.run_in_background(demo.process_upload(lease_id, contents, filename, metadata))
        return accepted(lease_id)

    try:
        # Upload to S3
        aws_client("s3").put_object(
            Bucket=settings.S3_BUCKET_NAME,
            Key=s3_key,
            Body=contents,
        )

        # Trigger Step Functions pipeline
        aws_client("stepfunctions").start_execution(
            stateMachineArn=settings.STEP_FUNCTION_ARN,
            name=str(lease_id),
            input=json.dumps({
                "detail": {
                    "bucket": {"name": settings.S3_BUCKET_NAME},
                    "object": {"key": s3_key},
                },
            }),
        )
    except Exception:
        logger.exception("Failed to initiate processing for lease %s", lease_id)
        lease.status = "failed"
        await db.commit()
        raise HTTPException(status_code=500, detail="An internal server error occurred while initiating document processing.")

    return accepted(lease_id)


async def find_lease(lease_id: str, db: AsyncSession) -> LeaseDocument:
    try:
        lease_uuid = uuid.UUID(lease_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid lease ID format.")

    result = await db.execute(
        select(LeaseDocument).where(LeaseDocument.id == lease_uuid)
    )
    lease = result.scalar_one_or_none()

    if not lease or demo.is_expired(lease):
        raise HTTPException(status_code=404, detail="Lease not found.")
    return lease


@router.get("/{lease_id}")
async def get_lease(
    lease_id: str,
    db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Get the status of a lease document by ID."""
    lease = await find_lease(lease_id, db)
    return {
        "lease_id": str(lease.id),
        "filename": lease.filename,
        "status": lease.status,
        "metadata": {
            key: value for key, value in (lease.metadata_ or {}).items() if key in PUBLIC_METADATA
        },
    }


@router.delete("/{lease_id}", status_code=204)
async def delete_lease(
    lease_id: str,
    db: AsyncSession = Depends(get_db)
) -> None:
    """Delete a lease with its chunks, and the original file if it was stored."""
    lease = await find_lease(lease_id, db)
    if lease.id == demo.SAMPLE_LEASE_ID:
        raise HTTPException(status_code=403, detail="The sample lease can't be deleted.")

    if lease.s3_url:
        bucket, _, key = lease.s3_url.removeprefix("s3://").partition("/")
        try:
            aws_client("s3").delete_object(Bucket=bucket, Key=key)
        except Exception:
            logger.exception("Failed to delete the stored file for lease %s", lease.id)
            raise HTTPException(status_code=500, detail="The lease couldn't be deleted. Please try again.")

    await demo.delete_lease(lease.id)
