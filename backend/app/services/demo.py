# backend/app/services/demo.py

"""Ingestion and clean-up for the public demo (DEMO_MODE), which runs without AWS."""

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Coroutine
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select, update

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.lease import LeaseChunk, LeaseDocument, utc_now
from app.rag.indexer import index_document
from app.services.document_processor import DocumentError, process_document

logger = logging.getLogger(__name__)

SAMPLE_LEASE_ID = uuid.UUID("5a3b1e00-0000-4000-8000-000000000001")
SAMPLE_LEASE_PATH = Path(__file__).resolve().parent.parent / "assets" / "sample-lease.pdf"
SAMPLE_LEASE_FILENAME = "sample-lease.pdf"

# Each PDF is held in memory while it is processed, and the host is small.
_ingest_slots = asyncio.Semaphore(2)
_background_tasks: set[asyncio.Task[None]] = set()


def run_in_background(coroutine: Coroutine[Any, Any, None]) -> None:
    """asyncio only keeps weak references to tasks, so hold on to them until they finish."""
    task = asyncio.create_task(coroutine)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def cancel_background_tasks() -> None:
    for task in _background_tasks:
        task.cancel()


def expires_at(lease: LeaseDocument) -> datetime | None:
    if not settings.DEMO_MODE or lease.id == SAMPLE_LEASE_ID or lease.created_at is None:
        return None
    return lease.created_at + timedelta(minutes=settings.DEMO_LEASE_TTL_MINUTES)


def is_expired(lease: LeaseDocument) -> bool:
    expiry = expires_at(lease)
    return expiry is not None and expiry <= utc_now()


async def _ingest(lease_id: uuid.UUID, contents: bytes, filename: str, metadata: dict) -> None:
    """Extract, chunk and embed one PDF, and record how it went on its row."""
    status = "completed"
    try:
        async with _ingest_slots:
            pages = await process_document(contents, filename, max_pages=settings.DEMO_MAX_PAGES)
            async with AsyncSessionLocal() as db:
                await index_document(lease_id, pages, db)
        metadata = {**metadata, "page_count": len(pages)}
    except DocumentError as exc:
        status, metadata = "failed", {**metadata, "error": str(exc)}
    except Exception:
        logger.exception("Processing failed for lease %s", lease_id)
        status = "failed"
        metadata = {**metadata, "error": "The document couldn't be processed. Please try again."}

    async with AsyncSessionLocal() as db:
        await db.execute(
            update(LeaseDocument)
            .where(LeaseDocument.id == lease_id)
            .values({LeaseDocument.status: status, LeaseDocument.metadata_: metadata})
        )
        await db.commit()


async def process_upload(
    lease_id: uuid.UUID, contents: bytes, filename: str, metadata: dict
) -> None:
    """Process an upload, then delete it once its time is up.

    Deletion waits on a timer per upload rather than a loop that polls the
    database, because polling would stop a serverless Postgres from ever sleeping.
    """
    await _ingest(lease_id, contents, filename, metadata)
    del contents
    await asyncio.sleep(settings.DEMO_LEASE_TTL_MINUTES * 60)
    await delete_lease(lease_id)


async def delete_lease(lease_id: uuid.UUID) -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(delete(LeaseChunk).where(LeaseChunk.document_id == lease_id))
        await db.execute(delete(LeaseDocument).where(LeaseDocument.id == lease_id))
        await db.commit()


async def clean_up_after_restart() -> None:
    """Delete the demo's earlier uploads: a restart loses their timers and any work in progress.

    Only touches rows the demo marked as its own, so pointing DEMO_MODE at a
    development database doesn't empty it.
    """
    is_demo_upload = LeaseDocument.metadata_["demo_upload"].as_boolean()
    async with AsyncSessionLocal() as db:
        upload_ids = select(LeaseDocument.id).where(is_demo_upload)
        await db.execute(delete(LeaseChunk).where(LeaseChunk.document_id.in_(upload_ids)))
        await db.execute(delete(LeaseDocument).where(is_demo_upload))
        await db.commit()


async def seed_sample_lease() -> None:
    """Index the bundled sample lease through the same steps as an upload.

    Skipped when it is already there from the same file and embedding model, so
    a restart doesn't pay for the embeddings again.
    """
    contents = SAMPLE_LEASE_PATH.read_bytes()
    version = f"{hashlib.sha256(contents).hexdigest()[:16]}:{settings.EMBEDDING_MODEL}"

    async with AsyncSessionLocal() as db:
        existing = (
            await db.execute(select(LeaseDocument).where(LeaseDocument.id == SAMPLE_LEASE_ID))
        ).scalar_one_or_none()
        if (
            existing
            and existing.status == "completed"
            and (existing.metadata_ or {}).get("sample_version") == version
        ):
            return

    metadata = {"file_size_bytes": len(contents), "sample_version": version}
    await delete_lease(SAMPLE_LEASE_ID)
    async with AsyncSessionLocal() as db:
        db.add(LeaseDocument(
            id=SAMPLE_LEASE_ID,
            filename=SAMPLE_LEASE_FILENAME,
            status="processing",
            metadata_=metadata,
        ))
        await db.commit()
    await _ingest(SAMPLE_LEASE_ID, contents, SAMPLE_LEASE_FILENAME, metadata)
