# backend/app/rag/agent.py

import json
import logging
import re
from collections.abc import AsyncIterator, Sequence
from typing import Any, Literal
from uuid import UUID

import httpx
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.rag.llm import complete, stream
from app.rag.prompts import (
    ANSWER_PROMPTS,
    REFUSAL,
    analyze_prompt,
    condense_prompt,
    relevance_prompt,
    rewrite_prompt,
)
from app.rag.retriever import hybrid_search

logger = logging.getLogger(__name__)

TOP_K = 5
RELEVANCE_THRESHOLD = 0.5
MAX_SEARCHES = 2

Strategy = Literal["agent", "direct"]


class ChunkResult(BaseModel):
    id: str
    text: str
    page: int
    score: float


class Turn(BaseModel):
    """An earlier question in the conversation, with its answer."""

    question: str
    answer: str


class QAState(BaseModel):
    lease_id: UUID
    query: str
    keywords: list[str] = Field(default_factory=list)
    retrieved_chunks: list[ChunkResult] = Field(default_factory=list)
    relevance_score: float | None = None
    answer: str | None = None
    searches: int = 0


with_retries = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.ConnectError, httpx.TimeoutException, ConnectionError)),
    reraise=True,
)
ask_model = with_retries(complete)


def parse_keywords(text: str) -> list[str] | None:
    try:
        keywords = json.loads(text)["keywords"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(keywords, list):
        return None
    return [str(keyword) for keyword in keywords] or None


async def search(lease_id: UUID, query: str) -> list[ChunkResult]:
    async with AsyncSessionLocal() as db:
        return [ChunkResult(**c) for c in await hybrid_search(db, lease_id, query, limit=TOP_K)]


# ── The agent's steps. Each returns only the fields it changes. ───────────────

async def analyze_query(state: QAState) -> dict[str, Any]:
    keywords = parse_keywords(await ask_model(analyze_prompt(state.query), "analyze"))
    if keywords is None:
        logger.warning("Failed to parse query analysis, falling back to the raw question.")
    return {"keywords": keywords or [state.query]}


async def retrieve_context(state: QAState) -> dict[str, Any]:
    return {
        "retrieved_chunks": await search(state.lease_id, " ".join(state.keywords)),
        "searches": state.searches + 1,
    }


async def check_relevance(state: QAState) -> dict[str, Any]:
    context = "\n".join(c.text for c in state.retrieved_chunks)
    reply = await ask_model(relevance_prompt(state.query, context), "check_relevance")
    try:
        return {"relevance_score": float(reply.strip())}
    except ValueError:
        logger.warning("Failed to parse relevance score, defaulting to 1.0.")
        return {"relevance_score": 1.0}


async def rewrite_query(state: QAState) -> dict[str, Any]:
    keywords = parse_keywords(await ask_model(rewrite_prompt(state.query, state.keywords), "rewrite"))
    if keywords is None:
        logger.warning("Failed to parse query rewrite, keeping the original keywords.")
    return {"keywords": keywords or state.keywords}


def should_retry(state: QAState) -> str:
    irrelevant = (state.relevance_score or 0.0) < RELEVANCE_THRESHOLD
    return "rewrite_query" if irrelevant and state.searches < MAX_SEARCHES else END


def build_graph() -> Any:
    workflow = StateGraph(QAState)
    workflow.add_node("analyze_query", analyze_query)
    workflow.add_node("retrieve_context", retrieve_context)
    workflow.add_node("check_relevance", check_relevance)
    workflow.add_node("rewrite_query", rewrite_query)

    workflow.set_entry_point("analyze_query")
    workflow.add_edge("analyze_query", "retrieve_context")
    workflow.add_edge("retrieve_context", "check_relevance")
    workflow.add_conditional_edges("check_relevance", should_retry, ["rewrite_query", END])
    workflow.add_edge("rewrite_query", "retrieve_context")
    return workflow.compile()


retrieval_agent = build_graph()


# ── Answering a question ──────────────────────────────────────────────────────

async def condense_question(question: str, history: Sequence[Turn]) -> str:
    """Turn a follow-up ("and if I'm late?") into a question that can be searched for."""
    recent = list(history)[-settings.MAX_HISTORY_TURNS:] if settings.MAX_HISTORY_TURNS else []
    if not recent:
        return question
    condensed = (await ask_model(condense_prompt(question, recent), "condense")).strip()
    return condensed or question


async def find_context(
    lease_id: UUID,
    question: str,
    history: Sequence[Turn] = (),
    strategy: Strategy | None = None,
) -> QAState:
    """Find the passages for a question, with the agent or with a single search."""
    query = await condense_question(question, history)
    state = QAState(lease_id=lease_id, query=query)
    if (strategy or settings.RAG_STRATEGY) == "agent":
        return QAState.model_validate(await retrieval_agent.ainvoke(state))
    chunks = await search(lease_id, query)
    return state.model_copy(update={"retrieved_chunks": chunks, "searches": 1})


def answer_prompt(state: QAState, version: str | None = None) -> str:
    build = ANSWER_PROMPTS[version or settings.ANSWER_PROMPT]
    return build(state.query, state.retrieved_chunks)


def stream_answer(state: QAState) -> AsyncIterator[str]:
    """Yield the answer as it is generated."""
    return stream(answer_prompt(state), "answer")


async def generate_answer(state: QAState, prompt_version: str | None = None) -> QAState:
    """The whole answer at once, from the same prompt. Used by the evaluation."""
    answer = await ask_model(answer_prompt(state, prompt_version), "answer")
    return state.model_copy(update={"answer": answer})


def is_refusal(answer: str) -> bool:
    return REFUSAL.rstrip(".").lower() in answer.lower()


def cited_pages(answer: str) -> set[int]:
    """The numbers in "(Page 4)", "Pages 2, 3 and 14" and the like."""
    pages: set[int] = set()
    for group in re.findall(r"\bpages?\s+(\d+(?:\s*(?:,|and|&)\s*(?:page\s+)?\d+)*)", answer, re.IGNORECASE):
        pages.update(int(number) for number in re.findall(r"\d+", group))
    return pages


def cited_chunks(answer: str, chunks: list[ChunkResult]) -> list[ChunkResult]:
    """The passages behind an answer: those on the pages it cites.

    A refusal has none. An answer that names no retrieved page keeps them all,
    so the reader can still see what the model was given.
    """
    if is_refusal(answer):
        return []
    pages = cited_pages(answer)
    return [c for c in chunks if c.page in pages] or chunks
