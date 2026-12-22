import pytest
from pydantic import ValidationError

from app.config import Settings


def make(**overrides) -> Settings:
    values = {"API_SECRET_KEY": "x", "DATABASE_URL": "postgresql+asyncpg://u:p@host/db"}
    return Settings(_env_file=None, **{**values, **overrides})


@pytest.mark.parametrize("given, expected", [
    # The form Neon's dashboard shows
    ("postgresql://u:p%40ss@ep-x.neon.tech/db?sslmode=require&channel_binding=require",
     "postgresql+asyncpg://u:p%40ss@ep-x.neon.tech/db?ssl=require"),
    ("postgres://u:p@host:5432/db", "postgresql+asyncpg://u:p@host:5432/db"),
    ("postgresql+asyncpg://u:p@host/db", "postgresql+asyncpg://u:p@host/db"),
])
def test_database_url_is_made_usable(given, expected):
    assert make(DATABASE_URL=given).DATABASE_URL == expected


def test_hosted_models_need_a_key(monkeypatch):
    monkeypatch.delenv("HOSTED_API_KEY", raising=False)
    with pytest.raises(ValidationError, match="HOSTED_API_KEY"):
        make(MODEL_PROVIDER="hosted")
