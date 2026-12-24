"""The evals decide which design is better, so their own data and scoring are tested."""

import json

import pytest

from evals.dataset import DATA, Question, gold_pages, load_documents, load_questions
from evals.report import rescored, write_report
from evals.scoring import citations_correct, contains, interval, is_correct

DOCUMENTS = load_documents()
QUESTIONS = load_questions("varied") + load_questions("templates")


def question(**fields) -> Question:
    return Question(**{
        "id": "q", "document": "lease-0", "category": "everyday", "question": "?",
        "answer_keys": [["35"]], "gold_quotes": ["..."], **fields,
    })


@pytest.mark.parametrize("item", QUESTIONS, ids=lambda q: q.id)
def test_every_question_rests_on_the_document(item):
    for quote in item.gold_quotes:
        assert DOCUMENTS[item.document].pages_with(quote), f"Not in {item.document}: {quote}"
    if item.answerable:
        assert item.answer_keys
        # Quoting the document's own words is a right answer, unless it takes a calculation
        if item.category not in ("calculation", "multi_hop"):
            assert is_correct(item, "No. " + " ".join(item.gold_quotes))
    assert is_correct(item, "I cannot find this in the lease.") != item.answerable


def test_question_ids_are_unique():
    assert len({q.id for q in QUESTIONS}) == len(QUESTIONS)


def test_generated_files_match_the_generator():
    from evals.build_leases import build

    leases, questions = build()
    assert leases == json.loads((DATA / "leases.json").read_text(encoding="utf-8"))
    assert questions == json.loads((DATA / "template_questions.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("answer", "key", "expected"), [
    ("You owe $1,850.00 a month.", "$1,850", True),
    ("You owe 1850 dollars.", "$1,850", True),
    ("You owe $11,850.", "$1,850", False),
    ("It is $18,500.", "$1,850", False),
    ("Up to 35 pounds.", "35", True),
    ("Up to 350 pounds.", "35", False),
    ("Pet rent is $35.", "35", False),
    ("See 35.2 for that.", "35", False),
    ("Within 35.", "35", True),
    ("You cannot.", "not", False),
    ("NOTICE is needed", "notice", True),
])
def test_contains(answer, key, expected):
    assert contains(answer, key) is expected


def test_a_page_number_is_not_the_answer():
    assert not is_correct(question(answer_keys=[["7"]]), "You must report it promptly (Page 7, Section 7.2).")
    assert is_correct(question(answer_keys=[["7"]]), "Within 7 days (Page 7).")


def test_every_fact_is_needed_but_any_wording_will_do():
    item = question(answer_keys=[["$1,450"], ["30", "thirty"]])
    assert is_correct(item, "Thirty days' notice and $1,450.00 (Page 11).")
    assert not is_correct(item, "$1,450.00 (Page 11).")


def test_an_unanswerable_question_needs_an_admission():
    item = question(answer_keys=[], gold_quotes=[])
    assert is_correct(item, "The lease does not mention a gym.")
    assert not is_correct(item, "Yes, there is a gym on the first floor.")


def test_only_a_plain_refusal_counts_against_an_answerable_question():
    assert is_correct(question(), "The lease does not specify breeds, but the limit is 35 pounds.")
    assert not is_correct(question(), "I cannot find this in the lease. Some leases allow 35 pounds.")


def test_citations():
    assert citations_correct("Yes (Page 3).", {3})
    assert citations_correct("Yes (Pages 3 and 4).", {3, 4, 7})
    assert not citations_correct("Yes (Page 3, Page 9).", {3})
    assert not citations_correct("Yes.", {3})


def test_gold_pages_cover_sentences_that_repeat():
    heating = next(q for q in QUESTIONS if "heating in winter" in q.question)
    assert len(gold_pages(heating, DOCUMENTS)) > 1


def test_interval():
    low, high = interval(9, 10)
    assert (round(low, 2), round(high, 2)) == (0.60, 0.98)
    assert interval(10, 10)[1] == 1.0


def test_the_report_scores_saved_answers_again():
    run = {"questions": "varied", "records": [
        {"id": "lease-1-1", "answer": "Within 21 days (Page 4).", "correct": False, "refused": True},
    ]}
    assert rescored(run)["records"][0] | {"id": ""} == {
        "id": "", "answer": "Within 21 days (Page 4).", "correct": True, "refused": False,
    }


def test_report():
    record = {
        "way": "direct/v1", "id": "a", "category": "everyday", "real_contract": False, "answerable": True,
        "question": "Pets?", "answer": "No | (Page 1)", "correct": False, "refused": False,
        "citations_correct": True, "found_gold": True, "searches": 1, "seconds": 2.0, "model_calls": 1,
        "input_tokens": 900, "output_tokens": 100, "cost_usd": 0.0004,
    }
    run = {
        "model": "m", "embedding_model": "e", "judge_model": "", "questions": "varied", "date": "2026-12-23",
        "records": [record, record | {"way": "agent/v1", "correct": True, "model_calls": 3}],
    }
    report = write_report([run], [])
    assert "**0%** (0/1; 0%–79%)" in report
    assert "| direct/v1 and agent/v1 | 0 | 1 |" in report
    assert "$0.40" in report
    assert "No \\| (Page 1)" in report
