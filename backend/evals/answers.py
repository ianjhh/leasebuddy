"""Asks the questions and scores the answers, for one or more ways of answering.

A way of answering is a strategy and a prompt version, such as "agent/v1" or
"direct/v2". Ways that share a strategy also share the passages it found, so a
difference between their scores comes from the prompt alone.

Run:  python -m evals.answers --ways direct/v1 direct/v2 agent/v1 --out results/gemini.json

Answers that are already in the output file are kept, so a run that stopped at
a free tier's daily limit continues where it left off.
"""

import argparse
import asyncio
import json
import time
from datetime import date
from pathlib import Path
from typing import Any, get_args

from app.config import settings
from app.observability.tracing import Trace, start_trace
from app.rag.agent import QAState, Strategy, find_context, generate_answer
from app.rag.llm import HostedModels
from app.rag.prompts import ANSWER_PROMPTS
from evals.dataset import Document, Question, QuestionSet, gold_pages, load_documents, load_questions, normalize
from evals.pacing import QuotaUsedUpError, patiently
from evals.scoring import citations_correct, is_correct, is_refusal

JUDGE_PROMPT = """You check answers that an assistant gave about a document.

Question: {question}
What the document says about it: {facts}
Passages the assistant was given:
{passages}

The assistant's answer: {answer}

Judge two things.
correct: does the answer tell the user the right thing, given what the document says about it?
If the document doesn't say, only an answer that admits this is correct.
supported: is every claim in the answer backed by the passages?

Return ONLY JSON: {{"correct": true or false, "supported": true or false}}"""


def found_gold(state: QAState, question: Question) -> bool:
    """Did the search return every sentence that the answer rests on?"""
    text = normalize(" ".join(chunk.text for chunk in state.retrieved_chunks))
    return all(normalize(quote) in text for quote in question.gold_quotes)


async def judge(model: HostedModels, question: Question, state: QAState, answer: str) -> dict[str, bool | None]:
    """A second opinion from another model. It is reported next to the score, not used in it."""
    prompt = JUDGE_PROMPT.format(
        question=state.query,
        facts=" / ".join(question.gold_quotes) or "Nothing. The document doesn't answer this question.",
        passages="\n".join(f"[Page {c.page}] {c.text}" for c in state.retrieved_chunks),
        answer=answer,
    )
    try:
        verdict = json.loads((await patiently(lambda: model.acomplete(prompt), waits=1)).text)
        return {"judged_correct": bool(verdict["correct"]), "judged_supported": bool(verdict["supported"])}
    except (ValueError, KeyError, TypeError, QuotaUsedUpError) as error:
        print(f"  no verdict for {question.id}: {type(error).__name__}", flush=True)
        return {"judged_correct": None, "judged_supported": None}


def make_record(
    way: str, question: Question, document: Document, state: QAState, answer: str, traces: list[Trace], seconds: float
) -> dict[str, Any]:
    gold = gold_pages(question, {document.id: document})
    return {
        "way": way,
        "id": question.id,
        "category": question.category,
        "real_contract": question.real_contract,
        "answerable": question.answerable,
        "question": question.question,
        "searched_for": state.query,
        "answer": answer,
        "correct": is_correct(question, answer),
        "refused": is_refusal(answer),
        "citations_correct": citations_correct(answer, gold) if question.answerable else None,
        "found_gold": found_gold(state, question) if question.answerable else None,
        "searches": state.searches,
        "seconds": round(seconds, 2),
        "model_calls": sum(t.model_calls for t in traces),
        "input_tokens": sum(t.input_tokens for t in traces),
        "output_tokens": sum(t.output_tokens for t in traces),
        "cost_usd": round(sum(t.cost_usd for t in traces), 7),
    }


async def search_for(question: Question, document: Document, strategy: Strategy) -> tuple[QAState, Trace, float]:
    with start_trace() as trace:
        started = time.perf_counter()
        state = await find_context(document.lease_id, question.question, question.history, strategy)
        return state, trace, time.perf_counter() - started


async def answer_from(state: QAState, prompt_version: str) -> tuple[str, Trace, float]:
    with start_trace() as trace:
        started = time.perf_counter()
        answer = (await generate_answer(state, prompt_version)).answer or ""
        return answer.strip(), trace, time.perf_counter() - started


async def run(args: argparse.Namespace) -> bool:
    documents = load_documents()
    questions = load_questions(args.questions)
    if args.shard:
        index, count = map(int, args.shard.split("/"))
        questions = questions[index - 1 :: count]

    output: dict[str, Any] = {"records": []}
    if args.out.exists():
        output = json.loads(args.out.read_text(encoding="utf-8"))
    output |= {
        "model": settings.LLM_MODEL,
        "embedding_model": settings.EMBEDDING_MODEL,
        "judge_model": args.judge,
        "questions": args.questions,
        "date": date.today().isoformat(),
    }
    done = {(r["way"], r["id"]) for r in output["records"]}
    judge_model = HostedModels(model=args.judge, reasoning_effort="low") if args.judge else None

    ways: dict[Strategy, list[str]] = {}
    for way in args.ways:
        strategy, version = way.split("/")
        ways.setdefault(strategy, []).append(version)

    print(f"{len(questions)} questions, {', '.join(args.ways)}, {settings.LLM_MODEL}")
    for number, question in enumerate(questions, start=1):
        document = documents[question.document]
        started, calls = time.monotonic(), 0
        for strategy, versions in ways.items():
            todo = [v for v in versions if (f"{strategy}/{v}", question.id) not in done]
            if not todo:
                continue
            try:
                state, search, search_seconds = await patiently(
                    lambda s=strategy: search_for(question, document, s)  # type: ignore[misc]
                )
                calls += search.model_calls
                for version in todo:
                    answer, answering, answer_seconds = await patiently(
                        lambda v=version: answer_from(state, v)  # type: ignore[misc]
                    )
                    calls += answering.model_calls
                    record = make_record(
                        f"{strategy}/{version}", question, document, state, answer,
                        [search, answering], search_seconds + answer_seconds,
                    )
                    if judge_model:
                        record |= await judge(judge_model, question, state, answer)
                    output["records"].append(record)
            except QuotaUsedUpError:
                print("The model API's daily limit is used up. Run this again tomorrow to continue.")
                return False
            finally:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(output, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

        scores = " ".join(
            f"{r['way']}={'ok' if r['correct'] else 'WRONG'}" for r in output["records"] if r["id"] == question.id
        )
        print(f"  {number}/{len(questions)} {question.id} {scores}", flush=True)
        if args.requests_per_minute:
            await asyncio.sleep(max(0.0, calls * 60 / args.requests_per_minute - (time.monotonic() - started)))
    return True


def way_of_answering(value: str) -> str:
    strategy, _, version = value.partition("/")
    if strategy not in get_args(Strategy) or version not in ANSWER_PROMPTS:
        raise argparse.ArgumentTypeError(f"{value} is not a strategy and prompt, such as agent/v1")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ways", nargs="+", type=way_of_answering,
                        default=[f"{settings.RAG_STRATEGY}/{settings.ANSWER_PROMPT}"],
                        help="default: how the app answers with the current settings")
    parser.add_argument("--questions", choices=get_args(QuestionSet), default="varied")
    parser.add_argument("--judge", default="", metavar="MODEL",
                        help="a hosted model for a second opinion; use another one than answers the questions")
    parser.add_argument("--requests-per-minute", type=int, default=0, help="stay below a free tier's limit")
    parser.add_argument("--shard", metavar="1/8", help="only this part of the questions")
    parser.add_argument("--out", type=Path, required=True)
    if not asyncio.run(run(parser.parse_args())):
        raise SystemExit(75)  # EX_TEMPFAIL: not a failure of the answers, try again later


if __name__ == "__main__":
    main()
