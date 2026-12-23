# backend/app/rag/indexer.py

import logging
import uuid
from typing import Any

from llama_index.core.node_parser import SentenceSplitter
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lease import LeaseChunk
from app.rag.llm import embed_texts

logger = logging.getLogger(__name__)


async def index_document(
    lease_id: uuid.UUID,
    extracted_pages: list[dict[str, Any]],
    db: AsyncSession
) -> int:
    """
    Takes a list of extracted pages, chunks them, generates vector embeddings,
    and saves everything to the database. Returns the total number of chunks created.
    """
    logger.info("Indexing lease %s...", lease_id)

    splitter = SentenceSplitter(chunk_size=512, chunk_overlap=50)
    texts: list[str] = []
    page_numbers: list[int] = []

    for page in extracted_pages:
        if not page["text"].strip():
            continue
        for chunk_text in splitter.split_text(page["text"]):
            texts.append(chunk_text)
            page_numbers.append(page["page_num"])

    embeddings = await embed_texts(texts)

    chunk_models = [
        LeaseChunk(
            id=uuid.uuid4(),
            document_id=lease_id,
            text_content=chunk_text,
            embedding=embedding,
            chunk_metadata={"page_number": page_num},
        )
        for chunk_text, page_num, embedding in zip(texts, page_numbers, embeddings, strict=True)
    ]

    db.add_all(chunk_models)
    await db.commit()

    total = len(chunk_models)
    logger.info("Indexing complete! Saved %d chunks for lease %s.", total, lease_id)
    return total
