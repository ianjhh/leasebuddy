"""
Renders one synthetic lease as the PDF the public demo opens (DEMO_MODE).

Run:  python -m evals.build_sample_pdf
Out:  app/assets/sample-lease.pdf
"""

import json
from html import escape
from pathlib import Path

import fitz

BASE = Path(__file__).resolve().parent.parent
CORPUS = BASE / "tests" / "evaluation" / "data" / "corpus.json"
OUT = BASE / "app" / "assets" / "sample-lease.pdf"

# The generator draws the term and the dates separately, so the lease says 18
# months but runs January 2027 to February 2028. The corpus stays as evaluated;
# the sample people read gets the term its dates add up to.
CORRECTIONS = {"for a period of 18 months": "for a period of 14 months"}

LETTER = fitz.paper_rect("letter")
BODY = LETTER + (64, 60, -64, -64)
CSS = """
body { font-family: serif; font-size: 10.5pt; line-height: 1.35; }
p { margin: 0 0 6pt 0; }
h1 { font-size: 15pt; text-align: center; margin: 0 0 12pt 0; }
h2 { font-size: 11pt; margin: 10pt 0 4pt 0; }
"""


def to_html(text: str) -> str:
    html = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        is_heading = line.isupper()
        numbered = line[:1].isdigit()
        tag = "h2" if is_heading and numbered else "h1" if is_heading else "p"
        html.append(f"<{tag}>{escape(line)}</{tag}>")
    return "".join(html)


def main() -> None:
    lease = json.loads(CORPUS.read_text(encoding="utf-8"))[0]
    applied = 0
    with fitz.open() as pdf:
        for page in lease["pages"]:
            text = page["text"]
            for wrong, right in CORRECTIONS.items():
                applied += text.count(wrong)
                text = text.replace(wrong, right)
            sheet = pdf.new_page(width=LETTER.width, height=LETTER.height)
            spare_height, _ = sheet.insert_htmlbox(BODY, to_html(text), css=CSS)
            if spare_height < 0:
                raise SystemExit(f"Page {page['page_num']} doesn't fit")
            sheet.insert_text(
                (64, LETTER.height - 32),
                f"Synthetic sample lease for the LeaseBuddy demo. Page {page['page_num']}",
                fontsize=8, color=(0.45, 0.45, 0.45),
            )
        if applied != len(CORRECTIONS):
            raise SystemExit(f"Expected {len(CORRECTIONS)} corrections, applied {applied}")
        pdf.set_metadata({"title": "Sample residential lease (synthetic)"})
        pdf.subset_fonts()
        OUT.parent.mkdir(parents=True, exist_ok=True)
        pdf.save(OUT, garbage=4, deflate=True)
    print(f"Wrote {len(lease['pages'])} pages to {OUT}")


if __name__ == "__main__":
    main()
