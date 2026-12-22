import json

import httpx
import pytest

from app.config import settings
from app.rag import llm as llm_module
from app.rag.llm import HostedModels, ModelBusyError, strip_code_fence


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    async def instant(_seconds):
        return None
    monkeypatch.setattr(llm_module.asyncio, "sleep", instant)


def models(handler) -> HostedModels:
    return HostedModels(transport=httpx.MockTransport(handler))


def test_strip_code_fence():
    assert strip_code_fence('```json\n{"keywords": []}\n```') == '{"keywords": []}'
    assert strip_code_fence("Rent is $5.") == "Rent is $5."


async def test_complete_retries_a_busy_api():
    statuses = iter([503, 429, 200])

    def handler(request):
        return httpx.Response(next(statuses), json={"choices": [{"message": {"content": "ok"}}]})

    assert (await models(handler).acomplete("hi")).text == "ok"


async def test_a_used_up_quota_is_reported_as_busy():
    with pytest.raises(ModelBusyError):
        await models(lambda request: httpx.Response(429, json={})).acomplete("hi")


async def test_complete_does_not_retry_a_bad_key():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(httpx.HTTPStatusError):
        await models(handler).acomplete("hi")
    assert len(calls) == 1


async def test_stream_yields_text_and_ignores_other_events():
    events = [
        'data: {"choices":[{"delta":{"role":"assistant"}}]}',
        'data: {"choices":[{"delta":{"content":"Rent "}}]}',
        'data: {"choices":[{"delta":{"content":"is $5."}}]}',
        'data: {"choices":[],"usage":{}}',
        "data: [DONE]",
    ]

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text="\n\n".join(events) + "\n\n")

    stream = await models(handler).astream_complete("hi")
    assert "".join([token.delta async for token in stream]) == "Rent is $5."


async def test_embeddings_are_batched_and_kept_in_order(monkeypatch):
    monkeypatch.setattr(llm_module, "EMBEDDING_BATCH_SIZE", 2)

    def handler(request):
        body = json.loads(request.content)
        assert body["dimensions"] == settings.VECTOR_DIMENSION
        rows = [{"index": i, "embedding": [float(t)]} for i, t in enumerate(body["input"])]
        return httpx.Response(200, json={"data": rows[::-1]})

    assert await models(handler).aget_text_embedding_batch(["1", "2", "3"]) == [[1.0], [2.0], [3.0]]
