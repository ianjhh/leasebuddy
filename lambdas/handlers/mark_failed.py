"""When any step fails for good: tell the person who is waiting for their lease."""

import json
from typing import Any

from handlers.common import database, lease_id_from

MESSAGE = "The document couldn't be processed. Please check the file and try again."


def handler(event: dict[str, Any], _context: object) -> dict[str, Any]:
    # The first step gets the S3 event; later ones get the lease id
    lease_id = event.get("lease_id") or lease_id_from(event["detail"]["object"]["key"])
    with database() as cursor:
        cursor.execute(
            """
            UPDATE lease_documents
            SET status = 'failed', metadata = (COALESCE(metadata, '{}') - 'pages') || %s
            WHERE id = %s
            """,
            (json.dumps({"error": MESSAGE}), lease_id),
        )
    return {"lease_id": lease_id}
