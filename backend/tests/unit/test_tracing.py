import json

import httpx
import pytest

from app.config import settings
from app.observability.tracing import start_trace
from app.rag import llm


@pytest.fixture
def prices(monkeypatch):
    monkeypatch.setattr(settings, "LLM_INPUT_PRICE_PER_M", 1.0)
    monkeypatch.setattr(settings, "LLM_OUTPUT_PRICE_PER_M", 10.0)


def use_api(monkeypatch, handler):
    monkeypatch.setattr(llm, "llm", llm.HostedModels(transport=httpx.MockTransport(handler)))


async def test_reported_tokens_are_priced(monkeypatch, prices):
    use_api(monkeypatch, lambda _: httpx.Response(200, json={
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 100},
    }))
    with start_trace() as trace:
        assert await llm.complete("hi", "answer") == "ok"
    assert (trace.input_tokens, trace.output_tokens) == (1000, 100)
    assert trace.cost_usd == pytest.approx(0.002)
    assert not trace.calls[0].estimated


async def test_streamed_usage_is_a_running_total(monkeypatch, prices):
    def handler(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        events = [
            {"choices": [{"delta": {"content": "Rent "}}], "usage": {"prompt_tokens": 50, "completion_tokens": 1}},
            {"choices": [{"delta": {"content": "is $5"}}], "usage": {"prompt_tokens": 50, "completion_tokens": 4}},
        ]
        return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n")

    use_api(monkeypatch, handler)
    with start_trace() as trace:
        assert "".join([t async for t in llm.stream("hi", "answer")]) == "Rent is $5"
    assert (trace.input_tokens, trace.output_tokens) == (50, 4)


async def test_missing_usage_is_estimated_and_marked(monkeypatch):
    use_api(monkeypatch, lambda _: httpx.Response(200, json={"choices": [{"message": {"content": "okay"}}]}))
    with start_trace() as trace:
        await llm.complete("x" * 400, "answer")
    assert trace.calls[0].estimated and trace.input_tokens == 100


async def test_calls_outside_a_question_are_not_recorded(monkeypatch):
    use_api(monkeypatch, lambda _: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    assert await llm.complete("hi", "answer") == "ok"


async def test_requests_are_spaced_out_for_free_tiers(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(settings, "HOSTED_REQUESTS_PER_MINUTE", 15)
    monkeypatch.setattr(llm.asyncio, "sleep", sleep)
    use_api(monkeypatch, lambda _: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    for _ in range(3):
        await llm.complete("hi", "answer")
    assert waits == pytest.approx([0, 4, 8], abs=0.1)
