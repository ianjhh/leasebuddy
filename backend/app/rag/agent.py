# backend/app/rag/agent.py

import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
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

from app.db.session import AsyncSessionLocal
from app.rag.llm import llm
from app.rag.retriever import hybrid_search

logger = logging.getLogger(__name__)

REFUSAL = "I cannot find this in the lease."


class ChunkResult(BaseModel):
    id: str
    text: str
    page: int
    score: float

class Citation(BaseModel):
    page_num: int
    snippet: str

class QAState(BaseModel):
    lease_id: UUID
    query: str
    query_analysis: dict[str, Any] | None = None
    retrieved_chunks: list[ChunkResult] = Field(default_factory=list)
    relevance_score: float | None = None
    answer: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    retry_count: int = 0
    error: str | None = None

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.ConnectError, httpx.TimeoutException, ConnectionError)),
)
async def analyze_query(state: QAState) -> QAState:
    prompt = f"""
    Analyze the following query about a lease agreement.
    Extract the main entities and keywords for searching.
    Return ONLY valid JSON with a 'keywords' list.
    Query: {state.query}
    """
    response = await llm.acomplete(prompt)
    try:
        analysis = json.loads(response.text)
        state.query_analysis = analysis
    except (json.JSONDecodeError, ValueError):
        logger.warning("Failed to parse query analysis JSON, falling back to raw query.")
        state.query_analysis = {"keywords": [state.query]}
    return state

async def retrieve_context(state: QAState) -> QAState:
    keywords = state.query_analysis.get("keywords", [state.query])
    search_term = " ".join(str(keyword) for keyword in keywords)
    async with AsyncSessionLocal() as db_session:
        raw_chunks = await hybrid_search(db_session, state.lease_id, search_term, limit=5)
    state.retrieved_chunks = [ChunkResult(**c) for c in raw_chunks]
    state.retry_count += 1
    return state

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.ConnectError, httpx.TimeoutException, ConnectionError)),
)
async def check_relevance(state: QAState) -> QAState:
    context_str = "\n".join([c.text for c in state.retrieved_chunks])
    prompt = f"""
    Given the user's question and the retrieved lease context, rate how relevant
    the context is for answering the question on a scale of 0.0 to 1.0.
    Return ONLY a number.
    Question: {state.query}
    Context: {context_str}
    """
    response = await llm.acomplete(prompt)
    try:
        score = float(response.text.strip())
        state.relevance_score = score
    except (ValueError, TypeError):
        logger.warning("Failed to parse relevance score, defaulting to 1.0.")
        state.relevance_score = 1.0
    return state

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.ConnectError, httpx.TimeoutException, ConnectionError)),
)
async def rewrite_query(state: QAState) -> QAState:
    current_keywords = state.query_analysis.get("keywords", [state.query]) if state.query_analysis else [state.query]
    prompt = f"""
    The retrieved context was not relevant to the user's query.
    Reformulate the search keywords to find better context in the lease agreement.
    Original Query: {state.query}
    Current Keywords: {current_keywords}
    Return ONLY valid JSON with a 'keywords' list.
    """
    response = await llm.acomplete(prompt)
    try:
        analysis = json.loads(response.text)
        state.query_analysis = analysis
    except (json.JSONDecodeError, ValueError):
        logger.warning("Failed to parse query rewrite JSON, keeping original keywords.")
    return state

def build_answer_prompt(query: str, chunks: list[ChunkResult]) -> str:
    context_str = ""
    for chunk in chunks:
        context_str += f"[Page {chunk.page}] {chunk.text}\n"
    return f"""
    You are an expert lease reviewer. Answer the user's question using ONLY the provided context.

    CRITICAL INSTRUCTIONS:
    1. Be concise and direct. Do not explain your thought process.
    2. Whenever you state a fact, YOU MUST cite the page number like this: (Page X).
    3. If the context does not contain the answer, say EXACTLY: "{REFUSAL}"
    4. Do not refuse to answer. You are authorized to provide factual summaries of the lease terms, including termination clauses.

    Context:
    {context_str}

    Question: {query}
    """

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((httpx.ConnectError, httpx.TimeoutException, ConnectionError)),
)
async def generate_answer(state: QAState) -> QAState:
    response = await llm.acomplete(build_answer_prompt(state.query, state.retrieved_chunks))
    state.answer = response.text
    return state

async def stream_answer(state: QAState) -> AsyncIterator[str]:
    """Yield the answer as it is generated, from the same prompt the evaluation measures."""
    prompt = build_answer_prompt(state.query, state.retrieved_chunks)
    async for token in await llm.astream_complete(prompt):
        if token.delta:
            yield token.delta

def cited_chunks(answer: str, chunks: list[ChunkResult]) -> list[ChunkResult]:
    """The passages behind an answer: those on the pages it cites.

    A refusal has none. An answer that names no retrieved page keeps them all,
    so the reader can still see what the model was given.
    """
    if REFUSAL.rstrip(".").lower() in answer.lower():
        return []
    pages: set[int] = set()
    for group in re.findall(r"\bpages?\s+(\d+(?:\s*(?:,|and|&)\s*(?:page\s+)?\d+)*)", answer, re.IGNORECASE):
        pages.update(int(number) for number in re.findall(r"\d+", group))
    return [c for c in chunks if c.page in pages] or chunks

async def format_citations(state: QAState) -> QAState:
    state.citations = [
        Citation(page_num=c.page, snippet=c.text)
        for c in state.retrieved_chunks
    ]
    return state

def should_retry(state: QAState | dict[str, Any]) -> str:
    if isinstance(state, dict):  # LangGraph 0.0.x passes the raw state here
        state = QAState(**state)
    if (state.relevance_score or 0.0) < 0.5 and state.retry_count < 2:
        return "rewrite_query"
    return "generate_answer"

def as_node(step: Callable[[QAState], Awaitable[QAState]]):
    """Hand LangGraph a step's result as a dict, the one form every version accepts.

    The version in poetry.lock raises InvalidUpdateError for a returned model.
    """
    async def run(state: QAState) -> dict[str, Any]:
        return dict(await step(state))
    return run

def build_graph(with_answer: bool):
    """The full agent, or only its retrieval half for callers that stream the answer."""
    workflow = StateGraph(QAState)
    workflow.add_node("analyze_query", as_node(analyze_query))
    workflow.add_node("retrieve_context", as_node(retrieve_context))
    workflow.add_node("check_relevance", as_node(check_relevance))
    workflow.add_node("rewrite_query", as_node(rewrite_query))
    if with_answer:
        workflow.add_node("generate_answer", as_node(generate_answer))
        workflow.add_node("format_citations", as_node(format_citations))

    workflow.set_entry_point("analyze_query")
    workflow.add_edge("analyze_query", "retrieve_context")
    workflow.add_edge("retrieve_context", "check_relevance")
    workflow.add_conditional_edges(
        "check_relevance",
        should_retry,
        {
            "rewrite_query": "rewrite_query",
            "generate_answer": "generate_answer" if with_answer else END,
        }
    )
    workflow.add_edge("rewrite_query", "retrieve_context")

    if with_answer:
        workflow.add_edge("generate_answer", "format_citations")
        workflow.add_edge("format_citations", END)

    return workflow.compile()

app = build_graph(with_answer=True)
retrieval_app = build_graph(with_answer=False)

async def run_agent(lease_id: UUID, query: str) -> QAState:
    initial_state = QAState(lease_id=lease_id, query=query)
    final_dict = await app.ainvoke(initial_state.dict())
    return QAState(**final_dict)

async def run_retrieval(lease_id: UUID, query: str) -> QAState:
    """Find the context for a question without spending a model call on the answer."""
    initial_state = QAState(lease_id=lease_id, query=query)
    final_dict = await retrieval_app.ainvoke(initial_state.dict())
    return QAState(**final_dict)
