# backend/app/db/migrate.py

"""Bring the database up to date when the app starts, so the migrations are the
only description of the schema."""

import asyncio
from pathlib import Path

from alembic.config import Config
from sqlalchemy import Connection, inspect

from alembic import command
from app.db.session import engine

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

# Earlier versions built the tables with create_all, which leaves no migration
# history. Those tables match this revision, so it is where they continue from.
CREATE_ALL_REVISION = "a1f4c9d2e8b7"


def _was_built_by_create_all(connection: Connection) -> bool:
    tables = inspect(connection).get_table_names()
    return "lease_documents" in tables and "alembic_version" not in tables


async def migrate() -> None:
    async with engine.connect() as connection:
        needs_stamp = await connection.run_sync(_was_built_by_create_all)

    config = Config(str(ALEMBIC_INI))
    config.attributes["keep_logging"] = True

    # Alembic's env.py starts its own event loop, so it needs its own thread.
    if needs_stamp:
        await asyncio.to_thread(command.stamp, config, CREATE_ALL_REVISION)
    await asyncio.to_thread(command.upgrade, config, "head")
