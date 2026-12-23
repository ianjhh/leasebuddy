"""Step 1: decide whether the file has text of its own or needs OCR."""

import urllib.parse
from pathlib import Path
from typing import Any

import fitz

from handlers.common import downloaded, lease_id_from

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
MIN_TEXT_CHARS = 50


def handler(event: dict[str, Any], _context: object) -> dict[str, Any]:
    bucket = event["detail"]["bucket"]["name"]
    key = urllib.parse.unquote_plus(event["detail"]["object"]["key"])

    extension = Path(key).suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        needs_ocr = True
    elif extension == ".pdf":
        with downloaded(bucket, key) as path, fitz.open(path) as document:
            text_length = sum(len(page.get_text().strip()) for page in document)
        needs_ocr = text_length < MIN_TEXT_CHARS
    else:
        raise ValueError(f"Unsupported file type: {extension}")

    return {
        "lease_id": lease_id_from(key),
        "bucket": bucket,
        "key": key,
        "needs_ocr": needs_ocr,
    }
