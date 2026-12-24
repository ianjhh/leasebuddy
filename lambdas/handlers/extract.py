"""Step 2: get the text of every page, with Textract for scans."""

import json
import time
from typing import Any

import fitz

from handlers.common import aws_client, database, downloaded

Page = dict[str, Any]

POLL_SECONDS = 2
OCR_TIMEOUT_SECONDS = 240  # Under the function's own timeout in template.yaml

# Spell out ligatures, as the API does: a stored "ﬂ" never matches a search for "fl"
TEXT_FLAGS = fitz.TEXTFLAGS_TEXT & ~fitz.TEXT_PRESERVE_LIGATURES


def read_pdf(bucket: str, key: str) -> list[Page]:
    with downloaded(bucket, key) as path, fitz.open(path) as document:
        return [
            {"page_num": number, "text": page.get_text(flags=TEXT_FLAGS)}
            for number, page in enumerate(document, start=1)
        ]


def run_ocr(bucket: str, key: str) -> list[Page]:
    textract = aws_client("textract")
    job_id = textract.start_document_text_detection(
        DocumentLocation={"S3Object": {"Bucket": bucket, "Name": key}}
    )["JobId"]

    deadline = time.monotonic() + OCR_TIMEOUT_SECONDS
    result = textract.get_document_text_detection(JobId=job_id)
    while result["JobStatus"] == "IN_PROGRESS":
        if time.monotonic() > deadline:
            raise TimeoutError("Textract did not finish in time")
        time.sleep(POLL_SECONDS)
        result = textract.get_document_text_detection(JobId=job_id)
    if result["JobStatus"] == "FAILED":
        raise RuntimeError(f"Textract failed: {result.get('StatusMessage', 'no reason given')}")

    page_count = result["DocumentMetadata"]["Pages"]
    lines: dict[int, list[str]] = {number: [] for number in range(1, page_count + 1)}
    while True:
        for block in result["Blocks"]:
            if block["BlockType"] == "LINE":
                lines.setdefault(block.get("Page", 1), []).append(block["Text"])
        # A long document comes back in several parts
        next_token = result.get("NextToken")
        if not next_token:
            break
        result = textract.get_document_text_detection(JobId=job_id, NextToken=next_token)

    return [{"page_num": number, "text": "\n".join(text)} for number, text in sorted(lines.items())]


def handler(event: dict[str, Any], _context: object) -> dict[str, Any]:
    read = run_ocr if event["needs_ocr"] else read_pdf
    pages = [
        {**page, "text": page["text"].replace("\x00", "")}  # PostgreSQL rejects NUL characters
        for page in read(event["bucket"], event["key"])
    ]
    if not any(page["text"].strip() for page in pages):
        raise ValueError("No text found in the document")

    with database() as cursor:
        cursor.execute(
            """
            UPDATE lease_documents
            SET status = 'extracted', metadata = COALESCE(metadata, '{}') || %s
            WHERE id = %s
            """,
            (json.dumps({"page_count": len(pages), "pages": pages}), event["lease_id"]),
        )
        if cursor.rowcount == 0:
            raise LookupError(f"Lease {event['lease_id']} does not exist")

    return {"lease_id": event["lease_id"]}
