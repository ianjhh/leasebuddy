# backend/app/api/dependencies.py

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import AsyncSessionLocal


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency to get a database session.
    'async with' opens a connection from the pool and hands it to the route via 'yield'.
    When the route finishes, the session is closed automatically.
    """
    async with AsyncSessionLocal() as session:
        yield session
