"""Turns result files into one readable report, and fails when a score is too low.

Run:  python -m evals.report results/*.json --out results/REPORT.md
      python -m evals.report results/check.json --min-correct 0.8
"""

import argparse
import json
from itertools import combinations
from pathlib import Path
from statistics import median
from typing import Any

from evals.dataset import load_documents, load_questions
from evals.scoring import interval, is_correct, is_refusal

Record = dict[str, Any]


def rescored(run: dict[str, Any]) -> dict[str, Any]:
    """Score the saved answers again, so that a corrected answer key counts for every run."""
    questions = {q.id: q for q in load_questions(run["questions"])}
    records = [
        r | {"correct": is_correct(questions[r["id"]], r["answer"]), "refused": is_refusal(r["answer"])}
        for r in run["records"]
    ]
    return run | {"records": records}


def share(rows: list[Record], key: str) -> str:
    """"86% (43/50)", leaving out the rows where the question doesn't arise."""
    counted = [r[key] for r in rows if r.get(key) is not None]
    return f"{sum(counted) / len(counted):.0%} ({sum(counted)}/{len(counted)})" if counted else "–"


def with_interval(rows: list[Record]) -> str:
    right = sum(r["correct"] for r in rows)
    low, high = interval(right, len(rows))
    return f"**{right / len(rows):.0%}** ({right}/{len(rows)}; {low:.0%}–{high:.0%})"


def table(header: list[str], rows: list[list[str]]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *("| " + " | ".join(row) + " |" for row in rows), ""]


def answers_section(name: str, runs: list[dict[str, Any]]) -> list[str]:
    records = [r for run in runs for r in run["records"]]
    ways = list(dict.fromkeys(r["way"] for r in records))
    by_way = {way: [r for r in records if r["way"] == way] for way in ways}
    judge = next((run["judge_model"] for run in runs if run.get("judge_model")), None)
    priced = any(r["cost_usd"] for r in records)

    lines = [f"## Answers: {name}", "",
             f"Measured {max(run['date'] for run in runs)} with the embeddings of `{runs[0]['embedding_model']}`, "
             f"on the *{runs[0]['questions']}* questions. Ranges are 95% confidence intervals.", ""]
    lines += table(
        ["", *ways],
        [
            ["Correct", *(with_interval(rows) for rows in by_way.values())],
            ["Questions with an answer", *(share([r for r in rows if r["answerable"]], "correct") for rows in by_way.values())],
            ["Admits that the document doesn't say", *(share([r for r in rows if not r["answerable"]], "correct") for rows in by_way.values())],
            ["Wrongly says it can't find it", *(share([r for r in rows if r["answerable"]], "refused") for rows in by_way.values())],
            ["Search found every sentence needed", *(share(rows, "found_gold") for rows in by_way.values())],
            ["Cites the right pages, and only those", *(share(rows, "citations_correct") for rows in by_way.values())],
            *([[f"Correct according to `{judge}`", *(share(rows, "judged_correct") for rows in by_way.values())],
               ["Backed by the passages, same judge", *(share(rows, "judged_supported") for rows in by_way.values())]]
              if judge else []),
            ["Model calls per question", *(f"{sum(r['model_calls'] for r in rows) / len(rows):.1f}" for rows in by_way.values())],
            ["Tokens per question", *(f"{sum(r['input_tokens'] + r['output_tokens'] for r in rows) / len(rows):,.0f}" for rows in by_way.values())],
            *([["Cost per 1,000 questions", *(f"${1000 * sum(r['cost_usd'] for r in rows) / len(rows):.2f}" for rows in by_way.values())]]
              if priced else []),
            ["Median time", *(f"{median(r['seconds'] for r in rows):.1f} s" for rows in by_way.values())],
        ],
    )

    groups: dict[str, Any] = {c.replace("_", " "): (lambda r, c=c: r["category"] == c)
                              for c in dict.fromkeys(r["category"] for r in records)}
    if any(r["real_contract"] for r in records):
        groups["on the synthetic leases"] = lambda r: not r["real_contract"]
        groups["on the real contracts"] = lambda r: r["real_contract"]
    lines += ["Correct, by kind of question:", ""]
    lines += table(["", *ways], [
        [label, *(share([r for r in rows if belongs(r)], "correct") for rows in by_way.values())]
        for label, belongs in groups.items()
    ])

    if len(ways) > 1:
        lines += ["Same questions, side by side:", ""]
        rows = []
        for one, two in combinations(ways, 2):
            first = {r["id"]: r["correct"] for r in by_way[one]}
            other = {r["id"]: r["correct"] for r in by_way[two]}
            both = first.keys() & other.keys()
            rows.append([f"{one} and {two}",
                         str(sum(first[i] and not other[i] for i in both)),
                         str(sum(other[i] and not first[i] for i in both))])
        lines += table(["", "only the first is right", "only the second is right"], rows)

    wrong = [r for r in records if not r["correct"]]
    lines += ["<details><summary>Every answer that was scored as wrong</summary>", ""]
    lines += table(["Way", "Question", "Answer"], [
        [r["way"], f"{r['question']} *({r['id']})*", r["answer"].replace("|", "\\|").replace("\n", " ")[:300]]
        for r in wrong
    ])
    return [*lines, "</details>", ""]


def retrieval_section(run: dict[str, Any]) -> list[str]:
    lines = [f"## Search: {run['embedding_model']}", "",
             f"Measured {run['date']}. How often the best results contain every sentence that the answer "
             "rests on. No language model is involved.", ""]
    for name in dict.fromkeys(r["questions"] for r in run["records"]):
        records = [r for r in run["records"] if r["questions"] == name]
        lines += table(
            [f"{name} ({len(records)} questions)", "best 1", "best 3", "best 5"],
            [[method, *(f"{sum((r['needed'][method] or 99) <= k for r in records) / len(records):.1%}" for k in (1, 3, 5))]
             for method in records[0]["needed"]],
        )
    return lines


def recall(run: dict[str, Any], questions: str) -> float:
    records = [r for r in run["records"] if r["questions"] == questions]
    return sum(r["needed"]["hybrid"] is not None for r in records) / len(records)


def write_report(answers: list[dict[str, Any]], searches: list[dict[str, Any]]) -> str:
    documents = load_documents().values()
    leases = [d for d in documents if d.id.startswith("lease-")]
    varied = load_questions("varied")
    lines = [
        "# Evaluation results", "",
        "Generated by `evals/report.py`. How this is measured, and what it doesn't show, is in "
        "[evals/README.md](../evals/README.md).", "",
        f"{len(varied)} hand-written questions ({sum(not q.answerable for q in varied)} of them have no answer in the "
        f"document) and {len(load_questions('templates'))} generated ones, on {len(leases)} synthetic leases and "
        f"{len(documents) - len(leases)} real contracts.", "",
    ]
    by_model: dict[str, list[dict[str, Any]]] = {}
    for run in answers:
        by_model.setdefault(run["model"], []).append(run)
    for model, runs in by_model.items():
        lines += answers_section(model, runs)
    for run in searches:
        lines += retrieval_section(run)
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--min-correct", type=float, metavar="SHARE", help="for every way of answering")
    parser.add_argument("--min-found", type=float, metavar="SHARE", help="for the hybrid search, on varied questions")
    args = parser.parse_args()

    runs = [json.loads(file.read_text(encoding="utf-8")) for file in args.files]
    answers = [rescored(run) for run in runs if "model" in run]
    searches = [run for run in runs if "model" not in run]
    report = write_report(answers, searches)
    if args.out:
        args.out.write_text(report, encoding="utf-8")
    print(report)

    failures = []
    if args.min_correct is not None:
        records = [r for run in answers for r in run["records"]]
        for way in dict.fromkeys(r["way"] for r in records):
            scores = [r["correct"] for r in records if r["way"] == way]
            if sum(scores) / len(scores) < args.min_correct:
                failures.append(f"{way} is right on {sum(scores) / len(scores):.0%}, below {args.min_correct:.0%}")
    if args.min_found is not None:
        failures += [
            f"the search finds the answer for {recall(run, 'varied'):.0%}, below {args.min_found:.0%}"
            for run in searches if recall(run, "varied") < args.min_found
        ]
    if failures:
        raise SystemExit("Too low: " + "; ".join(failures))


if __name__ == "__main__":
    main()
