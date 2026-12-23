"""The migrations against real databases, each in its own schema."""

import asyncio
import uuid

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings
from app.db import migrate as migrate_module
from app.models import Base

# The tables as the live demo's first version built them, with create_all
CREATE_ALL_TABLES = """
CREATE TABLE lease_documents (id UUID PRIMARY KEY, filename VARCHAR NOT NULL, s3_url VARCHAR,
    status VARCHAR, metadata JSONB, created_at TIMESTAMP);
CREATE TABLE lease_chunks (id UUID PRIMARY KEY, document_id UUID NOT NULL REFERENCES lease_documents (id),
    text_content VARCHAR NOT NULL, embedding vector(768) NOT NULL, chunk_metadata JSONB);
CREATE INDEX ix_chunk_embedding_hnsw ON lease_chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
INSERT INTO lease_documents (id, filename, status) VALUES (gen_random_uuid(), 'kept.pdf', 'completed');
"""


@pytest.fixture
def new_database(monkeypatch):
    name = f"migrations_{uuid.uuid4().hex[:8]}"
    url = settings.DATABASE_URL

    async def admin(statement):
        engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
        async with engine.connect() as connection:
            await connection.execute(text(statement))
        await engine.dispose()

    asyncio.run(admin(f"CREATE DATABASE {name}"))
    new_url = url.rsplit("/", 1)[0] + f"/{name}"
    monkeypatch.setattr(settings, "DATABASE_URL", new_url)
    yield new_url
    asyncio.run(admin(f"DROP DATABASE {name} WITH (FORCE)"))


def migrate_and_inspect(url, monkeypatch, before=""):
    async def go():
        engine = create_async_engine(url)
        monkeypatch.setattr(migrate_module, "engine", engine)
        async with engine.begin() as connection:
            await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            for statement in filter(str.strip, before.split(";")):
                await connection.execute(text(statement))

        await migrate_module.migrate()
        await migrate_module.migrate()  # Every start runs it, so it has to be repeatable

        def look(connection):
            differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
            indexes = {i["name"] for i in inspect(connection).get_indexes("lease_chunks")}
            return differences, indexes

        async with engine.connect() as connection:
            differences, indexes = await connection.run_sync(look)
            leases = await connection.scalar(text("SELECT count(*) FROM lease_documents"))
        await engine.dispose()
        return differences, indexes, leases
    return asyncio.run(go())


@pytest.mark.parametrize("before, leases_expected", [("", 0), (CREATE_ALL_TABLES, 1)], ids=["empty", "built_by_create_all"])
def test_migrations_build_what_the_models_describe(new_database, monkeypatch, before, leases_expected):
    differences, indexes, leases = migrate_and_inspect(new_database, monkeypatch, before)
    assert differences == []
    assert indexes == {"ix_lease_chunks_document_id"}
    assert leases == leases_expected
