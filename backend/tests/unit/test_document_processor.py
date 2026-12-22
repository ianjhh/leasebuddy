import fitz
import pytest

from app.services.document_processor import DocumentError, process_document


def pdf(pages: list[str], **save_options) -> bytes:
    with fitz.open() as document:
        for text in pages:
            document.new_page().insert_text((72, 72), text)
        return document.tobytes(**save_options)


async def test_reads_each_page():
    # A nearly empty cover page doesn't make the document a scan
    pages = await process_document(pdf(["Cover", "Monthly rent is $2,600, due on the first. " * 2]), "a.PDF")
    assert [p["page_num"] for p in pages] == [1, 2]
    assert "$2,600" in pages[1]["text"]


async def test_ligatures_are_spelled_out():
    with fitz.open() as document:
        document.new_page().insert_htmlbox((72, 72, 500, 500), "In any conflict the first office notice is final. " * 3)
        pages = await process_document(document.tobytes(), "a.pdf")
    assert "conflict" in pages[0]["text"] and "first office" in pages[0]["text"]


@pytest.mark.parametrize("contents, filename, message", [
    (b"not a pdf", "a.pdf", "couldn't be opened"),
    (pdf([""]), "a.pdf", "scan"),
    (pdf(["x"] * 4), "a.pdf", "The limit is 3"),
    (pdf(["x"], encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw"), "a.pdf", "password"),
    (b"", "a.png", "Only PDF"),
])
async def test_unusable_files_say_why(contents, filename, message):
    with pytest.raises(DocumentError, match=message):
        await process_document(contents, filename, max_pages=3)
