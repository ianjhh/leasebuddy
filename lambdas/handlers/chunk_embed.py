"""Step 3: cut each page into passages, embed them and store them for search."""

import json
import uuid
from typing import Any

from llama_index.core.node_parser import SentenceSplitter

from handlers.common import database, embed

# The same as in backend/app/rag/indexer.py
CHUNK_SIZE = 512
CHUNK_OVERLAP = 50


def handler(event: dict[str, Any], _context: object) -> dict[str, Any]:
    lease_id = event["lease_id"]
    with database() as cursor:
        cursor.execute("SELECT metadata FROM lease_documents WHERE id = %s", (lease_id,))
        row = cursor.fetchone()
    if row is None:
        raise LookupError(f"Lease {lease_id} does not exist")

    # Page by page, so that every passage knows exactly which page it is from
    splitter = SentenceSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    chunks = [
        (page["page_num"], text)
        for page in row[0]["pages"]
        if page["text"].strip()
        for text in splitter.split_text(page["text"])
    ]
    embeddings = embed([text for _, text in chunks])

    with database() as cursor:
        # Step Functions may run this step again after a failure
        cursor.execute("DELETE FROM lease_chunks WHERE document_id = %s", (lease_id,))
        cursor.executemany(
            """
            INSERT INTO lease_chunks (id, document_id, text_content, embedding, chunk_metadata)
            VALUES (%s, %s, %s, %s::vector, %s)
            """,
            [
                (str(uuid.uuid4()), lease_id, text, str(embedding), json.dumps({"page_number": page}))
                for (page, text), embedding in zip(chunks, embeddings, strict=True)
            ],
        )
        # The full text was only needed to get here
        cursor.execute(
            "UPDATE lease_documents SET status = 'completed', metadata = metadata - 'pages' WHERE id = %s",
            (lease_id,),
        )
    return {"lease_id": lease_id, "chunks": len(chunks)}
