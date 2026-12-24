"""Decides whether an answer is right by comparing it with the known facts.

No model is involved, so the same answer always gets the same score.
"""

import math
import re

from app.rag.agent import cited_pages
from evals.dataset import Question

REFUSED = [
    r"\b(?:cannot|can't|could not|couldn't) find\b",
    r"\bno information\b",
]
# Other ways to say that the document is silent. Only fair to count when it is:
# "the lease does not mention a limit, but..." can start a correct answer.
SILENT = [
    r"\b(?:does not|doesn't|do not|don't) "
    r"(?:state|specify|mention|address|include|provide|contain|say|cover|give|list|define)\b",
    r"\bnot (?:stated|specified|mentioned|found|addressed|covered|provided|included|given)\b",
]


# "(Page 7)" is not the answer to "within how many days?"
REFERENCES = re.compile(r"\b(?:pages?|sections?|clauses?|§)\s*\d+(?:\.\d+)*(?:\s*(?:,|and|&)\s*\d+(?:\.\d+)*)*", re.IGNORECASE)


def is_refusal(answer: str) -> bool:
    return any(re.search(pattern, answer, re.IGNORECASE) for pattern in REFUSED)


def contains(answer: str, key: str) -> bool:
    """Is this fact in the answer? "$1,850" also matches "1850.00", but not "$11,850"."""
    if re.fullmatch(r"\$[\d,]+(?:\.\d+)?", key):
        amount = key.strip("$").replace(",", "").split(".")[0]
        return re.search(rf"(?<![\d.]){amount}(?!\d)", answer.replace(",", "")) is not None
    if key.isdigit():  # "35" days, but not $35 or clause 35.2
        return re.search(rf"(?<![\w.$]){key}(?!\w|\.\d)", answer) is not None
    return re.search(rf"(?<!\w){re.escape(key)}(?!\w)", answer, re.IGNORECASE) is not None


def has_facts(answer: str, answer_keys: list[list[str]]) -> bool:
    answer = REFERENCES.sub("", answer)
    return all(any(contains(answer, key) for key in group) for group in answer_keys)


def is_correct(question: Question, answer: str) -> bool:
    if question.answerable:
        return has_facts(answer, question.answer_keys) and not is_refusal(answer)
    if is_refusal(answer) or any(re.search(p, answer, re.IGNORECASE) for p in SILENT):
        return True
    return bool(question.answer_keys) and has_facts(answer, question.answer_keys)


def citations_correct(answer: str, gold: set[int]) -> bool:
    """Every page the answer cites has a sentence that it rests on, and it cites at least one."""
    cited = cited_pages(answer)
    return bool(cited) and cited <= gold


def interval(successes: int, total: int) -> tuple[float, float]:
    """95% Wilson interval: how far the true rate could be from what was measured."""
    if not total:
        return 0.0, 1.0
    z = 1.96
    rate = successes / total
    middle = rate + z * z / (2 * total)
    spread = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)
