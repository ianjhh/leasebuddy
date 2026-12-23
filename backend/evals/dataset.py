"""The documents and questions that the evals run on.

Two sets of questions:
  varied     75 hand-written questions, worded the way people ask, on the
             synthetic leases and on five real contracts
  templates  222 generated questions, the same 37 on each synthetic lease
"""

import json
import re
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.rag.agent import Turn

DATA = Path(__file__).resolve().parent / "data"
RESULTS = Path(__file__).resolve().parent.parent / "results"

QuestionSet = Literal["varied", "templates"]


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


class Document(BaseModel):
    id: str
    title: str
    pages: list[dict[str, Any]]

    @property
    def lease_id(self) -> uuid.UUID:
        """The same on every run, so that results can be compared and resumed."""
        return uuid.uuid5(uuid.NAMESPACE_URL, f"leasebuddy-eval/{self.id}")

    def pages_with(self, quote: str) -> set[int]:
        return {p["page_num"] for p in self.pages if normalize(quote) in normalize(p["text"])}


class Question(BaseModel):
    id: str
    document: str
    category: str
    question: str
    history: list[Turn] = Field(default_factory=list)
    # Every group must be in the answer; inside a group, any one wording will do.
    answer_keys: list[list[str]]
    # The sentences that the answer rests on. Empty: the document has no answer.
    gold_quotes: list[str]

    @property
    def answerable(self) -> bool:
        return bool(self.gold_quotes)

    @property
    def real_contract(self) -> bool:
        return not self.document.startswith("lease-")


def _load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def load_documents() -> dict[str, Document]:
    leases = [
        Document(id=f"lease-{x['lease_index']}", title=x["title"], pages=x["pages"])
        for x in _load("leases.json")
    ]
    contracts = [Document(**x) for x in _load("contracts.json")]
    return {document.id: document for document in leases + contracts}


def load_questions(name: QuestionSet) -> list[Question]:
    file = "questions.json" if name == "varied" else "template_questions.json"
    return [Question(**x) for x in _load(file)]


def gold_pages(question: Question, documents: dict[str, Document]) -> set[int]:
    document = documents[question.document]
    return {page for quote in question.gold_quotes for page in document.pages_with(quote)}
