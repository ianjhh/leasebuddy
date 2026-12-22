import uuid
from types import SimpleNamespace

import pytest

from app.rag import agent
from app.rag.agent import ChunkResult, cited_chunks, run_agent, run_retrieval


class FakeLLM:
    """Scores the first retrieval as irrelevant, so the agent has to search again."""

    def __init__(self) -> None:
        self.scores = iter(["0.1", "0.9"])
        self.answers = 0

    async def acomplete(self, prompt: str) -> SimpleNamespace:
        if "rate how relevant" in prompt:
            return SimpleNamespace(text=next(self.scores))
        if "keywords" in prompt:
            return SimpleNamespace(text='{"keywords": ["rent", 5]}')
        self.answers += 1
        return SimpleNamespace(text="Rent is $5 (Page 2).")


@pytest.fixture
def fake_llm(monkeypatch):
    async def search(_db, _lease_id, _query, limit):
        return [{"id": "1", "text": "Rent is $5", "page": 2, "score": 1.0}]

    fake = FakeLLM()
    monkeypatch.setattr(agent, "llm", fake)
    monkeypatch.setattr(agent, "hybrid_search", search)
    return fake


async def test_agent_searches_again_then_answers(fake_llm):
    state = await run_agent(uuid.uuid4(), "What is the rent?")
    assert state.answer == "Rent is $5 (Page 2)."
    assert state.retry_count == 2
    assert [c.page_num for c in state.citations] == [2]


async def test_retrieval_alone_spends_no_call_on_the_answer(fake_llm):
    state = await run_retrieval(uuid.uuid4(), "What is the rent?")
    assert [c.page for c in state.retrieved_chunks] == [2]
    assert state.answer is None
    assert fake_llm.answers == 0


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
