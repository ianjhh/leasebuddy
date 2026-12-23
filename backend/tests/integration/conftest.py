import asyncio

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings
from app.db.migrate import migrate
from app.db.session import engine


@pytest.fixture
def migrated():
    """A database at the latest migration, for tests that don't start the app."""
    async def run():
        await migrate()
        await engine.dispose()
    asyncio.run(run())


@pytest.fixture
def connect():
    return lambda: create_async_engine(settings.DATABASE_URL)
