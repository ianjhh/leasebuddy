# backend/app/config.py

from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class Settings(BaseSettings):
    # App Settings
    PROJECT_NAME: str = "LeaseBuddy API"
    ENVIRONMENT: str = "development"

    # Server Settings
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]
    MAX_UPLOAD_SIZE_BYTES: int = 20 * 1024 * 1024  # 20 MB

    # Database Settings
    DATABASE_URL: str
    REDIS_URL: str = ""  # Empty: rate limits are kept in memory (single instance only)

    # Header holding the visitor's IP, set by a proxy that overwrites whatever the
    # client sent (CF-Connecting-IP on Render). Empty: X-Forwarded-For, then the socket.
    CLIENT_IP_HEADER: str = ""

    # AI Settings
    # "ollama" runs the models locally. "hosted" calls any OpenAI-compatible API
    # with LLM_MODEL and EMBEDDING_MODEL, for servers too small to run them.
    MODEL_PROVIDER: Literal["ollama", "hosted"] = "ollama"
    HOSTED_BASE_URL: str = GEMINI_OPENAI_BASE_URL
    HOSTED_API_KEY: str = ""
    HOSTED_REASONING_EFFORT: str = ""  # e.g. "minimal"; empty leaves the model's default
    HOSTED_REQUESTS_PER_MINUTE: int = 0  # Spaces calls out for free tiers; 0 means no limit
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    LLM_MODEL: str = "llama3.1:8b"
    EMBEDDING_MODEL: str = "nomic-embed-text"
    VECTOR_DIMENSION: int = 768  # nomic-embed-text outputs 768-dimensional vectors

    # How a question is answered. "agent" checks its own search and can search
    # again; "direct" searches once with the question. evals/ compares them.
    RAG_STRATEGY: Literal["agent", "direct"] = "agent"
    ANSWER_PROMPT: Literal["v1", "v2"] = "v1"
    MAX_HISTORY_TURNS: int = 3

    # USD per million tokens, to report what a question costs. Local models are free.
    LLM_INPUT_PRICE_PER_M: float = 0.0
    LLM_OUTPUT_PRICE_PER_M: float = 0.0
    EMBEDDING_PRICE_PER_M: float = 0.0

    # AWS Settings
    S3_BUCKET_NAME: str = ""
    STEP_FUNCTION_ARN: str = ""

    # Public demo: uploads are processed inside the API instead of on AWS, expire,
    # and are capped so that strangers can't run up the model bill.
    DEMO_MODE: bool = False
    DEMO_LEASE_TTL_MINUTES: int = 60
    DEMO_MAX_UPLOAD_BYTES: int = 10 * 1024 * 1024  # 10 MB
    DEMO_MAX_PAGES: int = 60
    DEMO_UPLOADS_PER_IP_PER_HOUR: int = 5
    DEMO_UPLOADS_PER_DAY: int = 50
    DEMO_QUESTIONS_PER_IP_PER_HOUR: int = 30
    DEMO_QUESTIONS_PER_DAY: int = 400
    MAX_QUESTION_CHARS: int = 500

    model_config = SettingsConfigDict(env_file="../.env", extra="ignore")

    @field_validator("DATABASE_URL")
    @classmethod
    def use_asyncpg(cls, url: str) -> str:
        """Accept the URL as hosts like Neon show it.

        They give postgresql://...?sslmode=require&channel_binding=require, but
        SQLAlchemy needs the asyncpg driver named, and asyncpg calls the option
        `ssl` and rejects `channel_binding`.
        """
        parts = urlsplit(url)
        if parts.scheme not in ("postgres", "postgresql", "postgresql+asyncpg"):
            return url
        query = [
            ("ssl" if key == "sslmode" else key, value)
            for key, value in parse_qsl(parts.query)
            if key != "channel_binding"
        ]
        return urlunsplit(parts._replace(scheme="postgresql+asyncpg", query=urlencode(query)))

    @model_validator(mode="after")
    def hosted_needs_key(self) -> "Settings":
        if self.MODEL_PROVIDER == "hosted" and not self.HOSTED_API_KEY:
            raise ValueError("HOSTED_API_KEY is required when MODEL_PROVIDER=hosted")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.DEMO_MAX_UPLOAD_BYTES if self.DEMO_MODE else self.MAX_UPLOAD_SIZE_BYTES


settings = Settings()  # type: ignore[call-arg]  # Values come from the environment
