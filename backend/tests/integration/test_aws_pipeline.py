"""The Lambda pipeline, step by step as Step Functions runs it, against real Postgres.

S3, Textract and the embedding model are stand-ins; everything else is the
deployed code.
"""

import asyncio
import json
import shutil
import sys
import uuid
from pathlib import Path

import fitz
import pytest
from sqlalchemy import text

from app.config import settings

REPOSITORY = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY / "lambdas"))

from handlers import chunk_embed, classify, common, extract, mark_failed  # noqa: E402

DEFINITION = json.loads((REPOSITORY / "infra" / "aws" / "pipeline.asl.json").read_text())
HANDLERS = {
    "Classify": classify.handler,
    "Extract": extract.handler,
    "ChunkAndEmbed": chunk_embed.handler,
    "MarkFailed": mark_failed.handler,
}


class FakeAWS:
    """S3 as a folder, and a Textract that answers in two parts after one wait."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.polls = 0

    def download_file(self, _bucket, key, path):
        shutil.copy(self.folder / Path(key).name, path)

    def start_document_text_detection(self, DocumentLocation):  # noqa: N803
        return {"JobId": "job"}

    def get_document_text_detection(self, JobId, NextToken=None):  # noqa: N803
        self.polls += 1
        if self.polls == 1:
            return {"JobStatus": "IN_PROGRESS"}
        page = 2 if NextToken else 1
        return {
            "JobStatus": "SUCCEEDED",
            "DocumentMetadata": {"Pages": 2},
            "Blocks": [{"BlockType": "PAGE", "Page": page},
                       {"BlockType": "LINE", "Page": page, "Text": f"Scanned text of page {page}"}],
            **({} if NextToken else {"NextToken": "more"}),
        }


@pytest.fixture
def aws(tmp_path, monkeypatch, migrated):
    fake = FakeAWS(tmp_path)
    for module in (common, extract):
        monkeypatch.setattr(module, "aws_client", lambda _service: fake)
    monkeypatch.setattr(extract, "POLL_SECONDS", 0)
    monkeypatch.setattr(chunk_embed, "embed", lambda texts: [[0.1] * 768 for _ in texts])
    monkeypatch.setenv("DATABASE_URL", settings.DATABASE_URL.replace("+asyncpg", ""))
    return fake


def sql(connect, statement, **params):
    async def go():
        engine = connect()
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), params)
            rows = [tuple(row) for row in result] if result.returns_rows else []
        await engine.dispose()
        return rows
    return asyncio.run(go())


def run_pipeline(event: dict) -> str:
    """Follow the state machine's own definition, including its Catch rules."""
    state, data = DEFINITION["StartAt"], event
    while DEFINITION["States"][state]["Type"] == "Task":
        definition = DEFINITION["States"][state]
        try:
            data = HANDLERS[state](data, None)
            state = definition.get("Next", "")
        except Exception as error:
            data, state = {**data, "error": str(error)}, definition["Catch"][0]["Next"]
        if not state:
            return "succeeded"
    return "failed"


def process(aws, connect, name: str, contents: bytes):
    """Upload a file the way the API does, and return how it ended up."""
    lease_id = uuid.uuid4()
    key = f"uploads/{lease_id}{Path(name).suffix}"
    (aws.folder / Path(key).name).write_bytes(contents)
    sql(connect, "INSERT INTO lease_documents (id, filename, status, metadata) "
                 "VALUES (:i, :n, 'processing', '{\"file_size_bytes\": 1}')", i=lease_id, n=name)
    outcome = run_pipeline({"detail": {"bucket": {"name": "b"}, "object": {"key": key}}})
    [(filename, status, metadata)] = sql(
        connect, "SELECT filename, status, metadata FROM lease_documents WHERE id = :i", i=lease_id)
    chunks = sql(connect, "SELECT (chunk_metadata->>'page_number')::int, text_content FROM lease_chunks "
                          "WHERE document_id = :i ORDER BY 1", i=lease_id)
    sql(connect, "DELETE FROM lease_chunks WHERE document_id = :i", i=lease_id)
    sql(connect, "DELETE FROM lease_documents WHERE id = :i", i=lease_id)
    return outcome, filename, status, metadata, chunks


def pdf(pages: list[str]) -> bytes:
    with fitz.open() as document:
        for page in pages:
            document.new_page().insert_textbox((72, 72, 500, 700), page)
        return document.tobytes()


def test_a_pdf_becomes_passages_with_their_real_pages(aws, connect):
    # Uneven pages: a guess from the position in the text would get these wrong
    pages = ["Cover.", "Rent is $2,000. " * 40, "Pets are allowed."]
    outcome, filename, status, metadata, chunks = process(aws, connect, "my lease.pdf", pdf(pages))
    assert (outcome, status, filename) == ("succeeded", "completed", "my lease.pdf")
    assert metadata == {"file_size_bytes": 1, "page_count": 3}, "the full text is not kept"
    assert {page for page, _ in chunks} == {1, 2, 3}
    assert all(page == 3 for page, passage in chunks if "Pets" in passage)


@pytest.mark.parametrize("name", ["scan.pdf", "photo.tiff"])
def test_a_scan_is_read_to_its_last_page(aws, connect, name):
    outcome, _, status, _, chunks = process(aws, connect, name, pdf([""]))
    assert (outcome, status) == ("succeeded", "completed")
    assert chunks == [(1, "Scanned text of page 1"), (2, "Scanned text of page 2")]


def test_a_broken_file_is_reported_as_failed(aws, connect):
    outcome, _, status, metadata, chunks = process(aws, connect, "broken.pdf", b"not a pdf")
    assert (outcome, status, chunks) == ("failed", "failed", [])
    assert "try again" in metadata["error"]


def test_a_failure_in_the_last_step_is_reported_too(aws, connect, monkeypatch):
    def broken(_texts):
        raise ConnectionError("model offline")
    monkeypatch.setattr(chunk_embed, "embed", broken)
    outcome, _, status, metadata, chunks = process(aws, connect, "lease.pdf", pdf(["Rent is $2,000. " * 9]))
    assert (outcome, status, chunks) == ("failed", "failed", [])
    assert "pages" not in metadata
