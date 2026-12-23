# backend/app/rag/retriever.py

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.llm import embed_text

RRF_K = 60
CANDIDATES_PER_RESULT = 10

# Every search is limited to one lease, which has a few hundred chunks at most.
# Comparing the question with all of them is exact and takes milliseconds, so
# there is no approximate (HNSW) index; the index that matters is on document_id.
HYBRID_SEARCH = text("""
WITH
lease AS MATERIALIZED (
    SELECT
        id,
        text_content,
        (chunk_metadata->>'page_number')::int AS page_number,
        embedding <=> CAST(:query_embedding AS vector) AS distance,
        to_tsvector('english', text_content) AS words
    FROM lease_chunks
    WHERE document_id = :lease_id
),
semantic_search AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY distance, id) AS rank
    FROM lease
    ORDER BY rank
    LIMIT :candidates
),
keyword_search AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank(words, query) DESC, id) AS rank
    FROM lease, plainto_tsquery('english', :query_text) AS query
    WHERE words @@ query
    ORDER BY rank
    LIMIT :candidates
),
fused AS (
    SELECT id, SUM(1.0 / (:rrf_k + rank)) AS score
    FROM (SELECT * FROM semantic_search UNION ALL SELECT * FROM keyword_search) AS ranked
    GROUP BY id
)
SELECT lease.id, lease.text_content, lease.page_number, fused.score
FROM fused JOIN lease USING (id)
ORDER BY fused.score DESC, lease.id
LIMIT :limit
""")


async def hybrid_search(
    db: AsyncSession,
    lease_id: UUID,
    query_text: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """
    Search one lease by meaning (vectors) and by words (full text), and merge
    the two rankings with Reciprocal Rank Fusion.
    """
    embedding = await embed_text(query_text)
    rows = await db.execute(HYBRID_SEARCH, {
        "query_embedding": "[" + ",".join(map(str, embedding)) + "]",
        "query_text": query_text,
        "lease_id": lease_id,
        "candidates": limit * CANDIDATES_PER_RESULT,
        "rrf_k": RRF_K,
        "limit": limit,
    })
    return [
        {
            "id": str(row.id),
            "text": row.text_content,
            "page": row.page_number,
            "score": float(row.score),
        }
        for row in rows
    ]
