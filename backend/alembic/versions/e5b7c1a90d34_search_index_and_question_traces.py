"""Index chunks by lease instead of by vector, and store question traces

Every search is limited to one lease, so Postgres never used the HNSW index: it
read the whole table and filtered. An index on document_id is what the query
needs, and dropping HNSW makes inserts cheaper.

Revision ID: e5b7c1a90d34
Revises: a1f4c9d2e8b7
Create Date: 2026-12-24
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = 'e5b7c1a90d34'
down_revision: str | Sequence[str] | None = 'a1f4c9d2e8b7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_chunk_embedding_hnsw")
    op.create_index("ix_lease_chunks_document_id", "lease_chunks", ["document_id"])
    op.create_table(
        "question_traces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("strategy", sa.String(), nullable=False),
        sa.Column("prompt_version", sa.String(), nullable=False),
        sa.Column("searches", sa.Integer(), nullable=False),
        sa.Column("model_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("first_token_ms", sa.Integer(), nullable=True),
        sa.Column("total_ms", sa.Integer(), nullable=False),
        sa.Column("helpful", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_question_traces_created_at", "question_traces", ["created_at"])


def downgrade() -> None:
    op.drop_table("question_traces")
    op.drop_index("ix_lease_chunks_document_id", "lease_chunks")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chunk_embedding_hnsw "
        "ON lease_chunks USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )
