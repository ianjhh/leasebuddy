"""Indexes the eval documents with the app's own indexer, replacing an earlier run's.

Run:  python -m evals.ingest
"""

import asyncio

from sqlalchemy import delete

from app.db.migrate import migrate
from app.db.session import AsyncSessionLocal, engine
from app.models.lease import LeaseDocument
from app.rag.indexer import index_document
from evals.dataset import load_documents
from evals.pacing import patiently


async def ingest() -> None:
    await migrate()
    documents = load_documents()
    total = 0
    for document in documents.values():
        async with AsyncSessionLocal() as db:
            await db.execute(delete(LeaseDocument).where(LeaseDocument.id == document.lease_id))
            db.add(LeaseDocument(
                id=document.lease_id,
                filename=f"{document.id}.pdf",
                status="completed",
                metadata_={"page_count": len(document.pages)},
            ))
            await db.commit()
            chunks = await patiently(lambda: index_document(document.lease_id, document.pages, db))
        total += chunks
        print(f"  {document.id}: {len(document.pages)} pages, {chunks} passages", flush=True)
    print(f"Indexed {len(documents)} documents, {total} passages.")
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(ingest())
