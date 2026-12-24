import uuid
from types import SimpleNamespace

import pytest

from app.observability.tracing import start_trace
from app.rag import agent, llm
from app.rag.agent import ChunkResult, QAState, cited_chunks, find_context, generate_answer
from app.rag.prompts import REFUSAL


class FakeLLM:
    """Scores the first search as irrelevant, so the agent has to search again."""

    def __init__(self) -> None:
        self.scores = iter(["0.1", "0.9"])

    async def acomplete(self, prompt: str) -> SimpleNamespace:
        if "rate how relevant" in prompt:
            return SimpleNamespace(text=next(self.scores))
        if "Reformulate" in prompt:
            return SimpleNamespace(text='{"keywords": ["base rent"]}')
        if "keywords" in prompt:
            return SimpleNamespace(text='{"keywords": ["rent", 5]}')
        return SimpleNamespace(text="Rent is $5 (Page 2).")


@pytest.fixture
def searches(monkeypatch) -> list[str]:
    """Stands in for the models and the database, and records what was searched for."""
    queries: list[str] = []

    async def search(_db, _lease_id, query, limit):
        queries.append(query)
        return [{"id": "1", "text": "Rent is $5", "page": 2, "score": 1.0}]

    monkeypatch.setattr(llm, "llm", FakeLLM())
    monkeypatch.setattr(agent, "hybrid_search", search)
    return queries


async def test_agent_searches_again_when_the_first_search_misses(searches):
    with start_trace() as trace:
        state = await find_context(uuid.uuid4(), "What is the rent?", strategy="agent")
    assert searches == ["rent 5", "base rent"]
    assert state.searches == 2
    assert [call.step for call in trace.calls] == [
        "analyze", "check_relevance", "rewrite", "check_relevance",
    ]


async def test_direct_search_uses_the_question_and_no_model_call(searches):
    with start_trace() as trace:
        state = await find_context(uuid.uuid4(), "What is the rent?", strategy="direct")
    assert searches == ["What is the rent?"]
    assert trace.model_calls == 0
    assert (await generate_answer(state)).answer == "Rent is $5 (Page 2)."


@pytest.mark.parametrize("reply, keywords", [
    ('{"keywords": ["rent", 5]}', ["rent", "5"]),
    ('{"keywords": []}', None),
    ('{"keywords": "rent"}', None),
    ('["rent"]', None),
    ("rent", None),
])
def test_parse_keywords(reply, keywords):
    assert agent.parse_keywords(reply) == keywords


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_answer_prompts_carry_the_context_and_the_refusal(version):
    state = QAState(
        lease_id=uuid.uuid4(), query="Are pets allowed?",
        retrieved_chunks=[ChunkResult(id="1", text="No pets.", page=7, score=1.0)],
    )
    prompt = agent.answer_prompt(state, version)
    assert "[Page 7] No pets." in prompt and "Are pets allowed?" in prompt and REFUSAL in prompt


@pytest.mark.parametrize("answer, pages", [
    ("Rent is $5 (Page 2).", [2]),
    ("See pages 2 and 7.", [2, 7]),
    ("Yes (Page 4, Page 7).", [4, 7]),
    ("I cannot find this in the lease.", []),
    ("Rent is $5.", [2, 4, 7]),
    ("Rent is $5 (Page 99).", [2, 4, 7]),
])
def test_cited_chunks(answer, pages):
    chunks = [ChunkResult(id=str(p), text="", page=p, score=1.0) for p in (2, 4, 7)]
    assert [c.page for c in cited_chunks(answer, chunks)] == pages
