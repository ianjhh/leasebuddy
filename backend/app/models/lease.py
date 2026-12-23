# backend/app/models/lease.py

import uuid
from datetime import UTC, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Float, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import settings
from app.models.base import Base


def utc_now() -> datetime:
    """Naive UTC, to match the TIMESTAMP WITHOUT TIME ZONE columns."""
    return datetime.now(UTC).replace(tzinfo=None)


class LeaseDocument(Base):
    """An uploaded lease."""

    __tablename__ = "lease_documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    filename: Mapped[str] = mapped_column(String)
    s3_url: Mapped[str | None] = mapped_column(String)
    # processing -> extracted (AWS only) -> completed, or failed
    status: Mapped[str | None] = mapped_column(String, default="processing")
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)

    chunks: Mapped[list["LeaseChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class LeaseChunk(Base):
    """A passage of a lease, on one page, with its embedding."""

    __tablename__ = "lease_chunks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lease_documents.id"), index=True)
    text_content: Mapped[str] = mapped_column(String)
    embedding: Mapped[Any] = mapped_column(Vector(settings.VECTOR_DIMENSION))
    chunk_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=dict)

    document: Mapped[LeaseDocument] = relationship(back_populates="chunks")


class QuestionTrace(Base):
    """What answering one question took. Holds no question, answer or lease id."""

    __tablename__ = "question_traces"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    outcome: Mapped[str] = mapped_column(String)  # answered, refused, busy, error or abandoned
    model: Mapped[str] = mapped_column(String)
    strategy: Mapped[str] = mapped_column(String)
    prompt_version: Mapped[str] = mapped_column(String)
    searches: Mapped[int]
    model_calls: Mapped[int]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_usd: Mapped[float] = mapped_column(Float)
    first_token_ms: Mapped[int | None]
    total_ms: Mapped[int]
    helpful: Mapped[bool | None]
