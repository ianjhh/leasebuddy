"""The public demo over HTTP and WebSocket, against real Postgres and stand-in models."""

import asyncio
import re
import time
import uuid
from types import SimpleNamespace

import fitz
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.websockets import WebSocketDisconnect

from app.config import settings
from app.main import app
from app.rag import indexer, llm
from app.rag.llm import ModelBusyError
from app.services import demo, rate_limit
from app.services.rate_limit import RateLimiter

SAMPLE = str(demo.SAMPLE_LEASE_ID)


def embed(content: str) -> list[float]:
    vector = [0.0] * settings.VECTOR_DIMENSION
    for word in re.findall(r"[a-z]+", content.lower()):
        vector[sum(map(ord, word)) % len(vector)] += 1.0
    vector[0] += 0.01
    return vector


class FakeModels:
    def __init__(self) -> None:
        self.answers = 0
        self.prompts: list[str] = []

    async def acomplete(self, prompt: str) -> SimpleNamespace:
        self.prompts.append(prompt)
        if "Rewrite the last question" in prompt:
            return SimpleNamespace(text="What is the late fee for rent?")
        return SimpleNamespace(text="0.9" if "rate how relevant" in prompt else "not json")

    async def astream_complete(self, prompt: str):
        self.answers += 1
        self.prompts.append(prompt)

        async def tokens():
            page = re.search(r"\[Page (\d+)\]", prompt).group(1)
            for word in ("Found ", f"(Page {page})."):
                yield SimpleNamespace(delta=word)
        return tokens()

    async def aget_text_embedding(self, content: str) -> list[float]:
        return embed(content)


@pytest.fixture
def models(monkeypatch):
    fake = FakeModels()

    async def embed_texts(texts):
        return [embed(t) for t in texts]

    monkeypatch.setattr(llm, "llm", fake)
    monkeypatch.setattr(llm, "embedding_model", fake)
    monkeypatch.setattr(indexer, "embed_texts", embed_texts)
    monkeypatch.setattr(rate_limit, "limiter", RateLimiter(""))
    monkeypatch.setattr(settings, "DEMO_MODE", True)
    return fake


@pytest.fixture
def client(models):
    with TestClient(app) as test_client:
        yield test_client


def lease_pdf(body: str = "The monthly rent is $2,600 and pets are allowed. " * 3) -> bytes:
    with fitz.open() as document:
        document.new_page().insert_textbox((72, 72, 500, 700), body)
        return document.tobytes()


def upload(client, contents: bytes | None = None, name: str = "lease.pdf"):
    contents = lease_pdf() if contents is None else contents
    return client.post("/api/leases/", files={"file": (name, contents, "application/pdf")})


def wait_until_processed(client, lease_id: str) -> dict:
    for _ in range(100):
        lease = client.get(f"/api/leases/{lease_id}").json()
        if lease.get("status") not in (None, "processing"):
            return lease
        time.sleep(0.05)
    raise AssertionError(f"Still processing: {lease}")


def ask(socket, question: str, **extra) -> tuple[str, list[dict]]:
    socket.send_json({"type": "query", "content": question, **extra})
    answer, citations = "", []
    while True:
        message = socket.receive_json()
        if message["type"] == "token":
            answer += message["content"]
        elif message["type"] == "citations":
            citations = message["data"]
        elif message["type"] == "error":
            return message["message"], []
        else:
            return answer, citations


def run_sql(statement: str, **params):
    async def go():
        engine = create_async_engine(settings.DATABASE_URL)
        async with engine.begin() as conn:
            result = await conn.execute(text(statement), params)
            rows = result.scalar() if result.returns_rows else None
        await engine.dispose()
        return rows
    return asyncio.run(go())


def test_upload_ask_and_delete(client):
    response = upload(client)
    assert response.status_code == 202
    lease_id = response.json()["lease_id"]
    assert wait_until_processed(client, lease_id)["status"] == "completed"

    with client.websocket_connect(f"/ws/chat/{lease_id}") as socket:
        answer, citations = ask(socket, "What is the rent?")
        assert answer == "Found (Page 1)."
        assert citations[0]["page_num"] == 1

        assert client.delete(f"/api/leases/{lease_id}").status_code == 204
        assert "no longer available" in ask(socket, "Still there?")[0]
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4404

    assert client.get(f"/api/leases/{lease_id}").status_code == 404
    assert run_sql("SELECT count(*) FROM lease_chunks WHERE document_id = :i", i=uuid.UUID(lease_id)) == 0


def test_sample_lease_is_ready_and_protected(client):
    config = client.get("/api/config").json()
    assert config["sample_lease_id"] == SAMPLE
    lease = wait_until_processed(client, SAMPLE)
    assert lease["status"] == "completed" and lease["metadata"]["page_count"] == 16
    assert client.delete(f"/api/leases/{SAMPLE}").status_code == 403
    assert client.get("/api/sample-lease.pdf").content.startswith(b"%PDF")


def test_unusable_files_are_explained(client):
    assert upload(client, name="photo.png").status_code == 400
    assert upload(client, b"0" * (settings.max_upload_bytes + 1)).status_code == 413
    lease = wait_until_processed(client, upload(client, b"junk").json()["lease_id"])
    assert lease["status"] == "failed"
    assert "couldn't be opened" in lease["metadata"]["error"]


def test_uploads_expire(client, monkeypatch):
    lease_id = upload(client).json()["lease_id"]
    wait_until_processed(client, lease_id)
    run_sql("UPDATE lease_documents SET created_at = created_at - interval '61 minutes' WHERE id = :i",
            i=uuid.UUID(lease_id))
    assert client.get(f"/api/leases/{lease_id}").status_code == 404
    with client.websocket_connect(f"/ws/chat/{lease_id}") as socket:
        assert "no longer available" in ask(socket, "Rent?")[0]


def test_restart_deletes_demo_uploads_only(models):
    other = uuid.uuid4()
    with TestClient(app) as client:
        lease_id = upload(client).json()["lease_id"]
        wait_until_processed(client, lease_id)
        wait_until_processed(client, SAMPLE)
    run_sql("INSERT INTO lease_documents (id, filename, status, metadata) "
            "VALUES (:i, 'mine.pdf', 'completed', '{}')", i=other)
    try:
        with TestClient(app):
            remaining = "SELECT count(*) FROM lease_documents WHERE id = :i"
            assert run_sql(remaining, i=uuid.UUID(lease_id)) == 0
            assert run_sql(remaining, i=other) == 1
            assert run_sql(remaining, i=demo.SAMPLE_LEASE_ID) == 1
    finally:
        run_sql("DELETE FROM lease_documents WHERE id = :i", i=other)


def test_visitor_and_daily_limits(client, models, monkeypatch):
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "CF-Connecting-IP")
    monkeypatch.setattr(settings, "DEMO_QUESTIONS_PER_IP_PER_HOUR", 1)
    monkeypatch.setattr(settings, "DEMO_QUESTIONS_PER_DAY", 2)
    monkeypatch.setattr(settings, "DEMO_UPLOADS_PER_IP_PER_HOUR", 1)
    wait_until_processed(client, SAMPLE)

    def ask_as(ip: str, questions: int) -> list[str]:
        headers = {"CF-Connecting-IP": ip, "X-Forwarded-For": str(uuid.uuid4())}
        with client.websocket_connect(f"/ws/chat/{SAMPLE}", headers=headers) as socket:
            return [ask(socket, "What is the rent?")[0] for _ in range(questions)]

    first, second = ask_as("1.1.1.1", 2)
    assert first.startswith("Found") and "1 questions an hour" in second
    assert ask_as("2.2.2.2", 1)[0].startswith("Found")
    assert "today's questions" in ask_as("3.3.3.3", 1)[0]
    assert models.answers == 2

    assert upload(client).status_code == 202
    assert upload(client).status_code == 429


def test_a_busy_model_is_explained_and_chat_goes_on(client, models, monkeypatch):
    wait_until_processed(client, SAMPLE)
    working = models.astream_complete

    async def busy(_prompt):
        raise ModelBusyError

    with client.websocket_connect(f"/ws/chat/{SAMPLE}") as socket:
        monkeypatch.setattr(models, "astream_complete", busy)
        assert "try again in a minute" in ask(socket, "What is the rent?")[0]
        monkeypatch.setattr(models, "astream_complete", working)
        assert ask(socket, "What is the rent?")[0].startswith("Found")


def test_bad_messages_and_other_sites_are_turned_away(client, models):
    wait_until_processed(client, SAMPLE)
    with client.websocket_connect(f"/ws/chat/{SAMPLE}") as socket:
        for junk in ("not json", "[]", '{"type": "query", "content": 5}'):
            socket.send_text(junk)
        assert "under 500 characters" in ask(socket, "x" * 501)[0]
    assert models.answers == 0
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"/ws/chat/{SAMPLE}", headers={"Origin": "https://evil.example"}),
    ):
        pass


def test_a_follow_up_question_uses_the_conversation(client, models):
    wait_until_processed(client, SAMPLE)
    history = [{"question": f"Question {n}", "answer": "A" * 5000} for n in range(6)]
    history.append({"question": "How much is the rent?", "answer": "$2,600 (Page 2)"})
    with client.websocket_connect(f"/ws/chat/{SAMPLE}") as socket:
        ask(socket, "and if I'm late?", history=history)

    condense = models.prompts[0]
    assert "How much is the rent?" in condense and "and if I'm late?" in condense
    assert "Question 3" not in condense, "only the last few turns are sent"
    assert len(condense) < 5000, "long answers are cut"
    # The answer prompt gets the question that stands on its own
    assert "What is the late fee for rent?" in models.prompts[-1]


def test_a_first_question_spends_no_call_on_the_conversation(client, models):
    wait_until_processed(client, SAMPLE)
    with client.websocket_connect(f"/ws/chat/{SAMPLE}") as socket:
        ask(socket, "What is the rent?")
    assert not any("Rewrite the last question" in p for p in models.prompts)


@pytest.mark.parametrize(("strategy", "model_calls"), [("direct", 1), ("agent", 3)])
def test_answers_are_measured_and_can_be_rated(client, monkeypatch, strategy, model_calls):
    monkeypatch.setattr(settings, "RAG_STRATEGY", strategy)
    monkeypatch.setattr(settings, "LLM_INPUT_PRICE_PER_M", 0.25)
    wait_until_processed(client, SAMPLE)
    run_sql("DELETE FROM question_traces")
    with client.websocket_connect(f"/ws/chat/{SAMPLE}") as socket:
        socket.send_json({"type": "query", "content": "What is the rent?"})
        while (message := socket.receive_json())["type"] != "done":
            pass
    trace = message["trace"]
    assert trace["model_calls"] == model_calls
    assert trace["cost_usd"] > 0

    rating = {"trace_id": trace["id"], "helpful": True}
    assert client.post("/api/feedback", json=rating).status_code == 204
    unknown = {"trace_id": str(uuid.uuid4()), "helpful": True}
    assert client.post("/api/feedback", json=unknown).status_code == 404

    stats = client.get("/api/stats").json()
    assert (stats["questions"], stats["helpful"], stats["failed"]) == (1, 1, 0)
    assert stats["model_calls_avg"] == model_calls and stats["cost_avg_usd"] > 0


def test_extracted_text_stays_on_the_server(client):
    lease_id = upload(client).json()["lease_id"]
    wait_until_processed(client, lease_id)
    run_sql("UPDATE lease_documents SET metadata = metadata || '{\"pages\": [\"secret\"]}' WHERE id = :i",
            i=uuid.UUID(lease_id))
    assert client.get(f"/api/leases/{lease_id}").json()["metadata"].keys() <= {
        "file_size_bytes", "page_count", "error",
    }
