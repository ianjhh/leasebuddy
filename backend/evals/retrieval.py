"""Does the search find the right passages? Compares the app's hybrid search with
its two halves, on every question that has an answer.

A search succeeds when the passages it returns contain every sentence that the
answer rests on. No language model is involved, only the embedding model.

Run:  python -m evals.retrieval --out results/retrieval.json
"""

import argparse
import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.session import AsyncSessionLocal, engine
from app.rag.llm import embed_text
from app.rag.retriever import hybrid_search
from evals.dataset import Question, load_documents, load_questions, normalize

TOP_K = 5

Search = Callable[[AsyncSession, UUID, str], Awaitable[list[str]]]


async def hybrid(db: AsyncSession, lease_id: UUID, query: str) -> list[str]:
    return [chunk["text"] for chunk in await hybrid_search(db, lease_id, query, limit=TOP_K)]


async def meaning_only(db: AsyncSession, lease_id: UUID, query: str) -> list[str]:
    vector = "[" + ",".join(map(str, await embed_text(query))) + "]"
    rows = await db.execute(text("""
        SELECT text_content FROM lease_chunks WHERE document_id = :lease_id
        ORDER BY embedding <=> CAST(:vector AS vector), id LIMIT :top_k
    """), {"vector": vector, "lease_id": lease_id, "top_k": TOP_K})
    return list(rows.scalars())


async def words_only(db: AsyncSession, lease_id: UUID, query: str) -> list[str]:
    rows = await db.execute(text("""
        SELECT text_content FROM lease_chunks, plainto_tsquery('english', :query) AS query
        WHERE document_id = :lease_id AND to_tsvector('english', text_content) @@ query
        ORDER BY ts_rank(to_tsvector('english', text_content), query) DESC, id LIMIT :top_k
    """), {"query": query, "lease_id": lease_id, "top_k": TOP_K})
    return list(rows.scalars())


METHODS: dict[str, Search] = {"hybrid": hybrid, "meaning only": meaning_only, "words only": words_only}


def passages_needed(passages: list[str], question: Question) -> int | None:
    """How many of the best results it takes to have every sentence. None: not found."""
    for count in range(1, len(passages) + 1):
        found = normalize(" ".join(passages[:count]))
        if all(normalize(quote) in found for quote in question.gold_quotes):
            return count
    return None


async def run() -> dict[str, Any]:
    documents = load_documents()
    records = []
    async with AsyncSessionLocal() as db:
        for name in ("varied", "templates"):
            # A follow-up can't be searched for until the model has rewritten it
            questions = [q for q in load_questions(name) if q.answerable and not q.history]  # type: ignore[arg-type]
            for question in questions:
                lease_id = documents[question.document].lease_id
                records.append({
                    "questions": name,
                    "id": question.id,
                    "question": question.question,
                    "needed": {
                        method: passages_needed(await search(db, lease_id, question.question), question)
                        for method, search in METHODS.items()
                    },
                })
            print(f"  {name}: {len(questions)} questions", flush=True)
    await engine.dispose()
    return {"embedding_model": settings.EMBEDDING_MODEL, "date": date.today().isoformat(), "records": records}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output = asyncio.run(run())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
