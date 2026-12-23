# backend/app/services/document_processor.py

import asyncio
import logging
from typing import Any

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

MIN_TEXT_CHARS = 50

# Spell out ligatures: "conﬂict" stored with a single "ﬂ" character would never
# match a keyword search for "conflict".
TEXT_FLAGS = fitz.TEXTFLAGS_TEXT & ~fitz.TEXT_PRESERVE_LIGATURES


class DocumentError(Exception):
    """A problem with the uploaded file itself. The message is shown to the user."""


def _extract_pdf_pages(file_bytes: bytes, max_pages: int | None) -> list[dict[str, Any]]:
    """Synchronous PDF text extraction — runs in a thread pool."""
    try:
        pdf_document = fitz.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise DocumentError("This file couldn't be opened as a PDF. It may be damaged.") from exc

    with pdf_document:
        if pdf_document.needs_pass:
            raise DocumentError("This PDF is password-protected. Please upload an unlocked copy.")
        if max_pages is not None and len(pdf_document) > max_pages:
            raise DocumentError(
                f"This PDF has {len(pdf_document)} pages. The limit is {max_pages}."
            )
        extracted_pages = [
            # PostgreSQL text columns reject NUL characters, which some PDFs contain.
            {"page_num": number, "text": page.get_text(flags=TEXT_FLAGS).replace("\x00", "")}
            for number, page in enumerate(pdf_document, start=1)
        ]

    if sum(len(page["text"].strip()) for page in extracted_pages) < MIN_TEXT_CHARS:
        raise DocumentError(
            "This PDF looks like a scan with no selectable text, which isn't supported here. "
            "Please upload a digitally created PDF."
        )
    return extracted_pages


async def process_document(
    file_bytes: bytes, filename: str, max_pages: int | None = None
) -> list[dict[str, Any]]:
    """
    Extracts a PDF's text page by page, without AWS.
    Returns a list of dicts, one per page: [{"page_num": 1, "text": "..."}, ...]
    Raises DocumentError when the file can't be read.
    """
    extension = filename.split(".")[-1].lower() if "." in filename else ""

    if extension != "pdf":
        raise DocumentError("Only PDF files are supported here.")

    logger.info("PDF detected. Offloading extraction to thread pool...")
    return await asyncio.to_thread(_extract_pdf_pages, file_bytes, max_pages)
