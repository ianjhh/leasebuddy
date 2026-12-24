"""What the pipeline's steps share: storage, the database and embeddings."""

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import boto3
import httpx
import psycopg2

EMBEDDING_BATCH_SIZE = 32
EMBEDDING_DIMENSIONS = 768


def aws_client(service: str) -> Any:
    # AWS_ENDPOINT_URL points at LocalStack during local development
    return boto3.client(service, endpoint_url=os.getenv("AWS_ENDPOINT_URL"))


@contextmanager
def database() -> Iterator[Any]:
    """A cursor in one transaction: committed at the end, rolled back on an error."""
    connection = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        with connection, connection.cursor() as cursor:
            yield cursor
    finally:
        connection.close()


@contextmanager
def downloaded(bucket: str, key: str) -> Iterator[str]:
    """The S3 object as a local file, removed afterwards: Lambda reuses /tmp."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / Path(key).name)
        aws_client("s3").download_file(bucket, key, path)
        yield path


def lease_id_from(key: str) -> str:
    """The API stores uploads as uploads/<lease id>.<extension>."""
    return Path(key).stem


def embed(texts: list[str]) -> list[list[float]]:
    """Embed with the same model as the API, or searches would compare unrelated vectors."""
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        vectors += _embed_batch(texts[start : start + EMBEDDING_BATCH_SIZE])
    return vectors


def _embed_batch(texts: list[str]) -> list[list[float]]:
    model = os.environ["EMBEDDING_MODEL"]
    if os.getenv("MODEL_PROVIDER", "ollama") == "hosted":
        response = httpx.post(
            f"{os.environ['HOSTED_BASE_URL'].rstrip('/')}/embeddings",
            headers={"Authorization": f"Bearer {os.environ['HOSTED_API_KEY']}"},
            json={"model": model, "input": texts, "dimensions": EMBEDDING_DIMENSIONS},
            timeout=120.0,
        )
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda row: row.get("index", 0))
        return [row["embedding"] for row in rows]

    response = httpx.post(
        f"{os.environ['OLLAMA_BASE_URL'].rstrip('/')}/api/embed",
        json={"model": model, "input": texts},
        timeout=120.0,
    )
    response.raise_for_status()
    result: list[list[float]] = response.json()["embeddings"]
    return result
