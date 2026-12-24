# How the answers are evaluated

Results: [../results/REPORT.md](../results/REPORT.md)

## The questions

| Set | Questions | What it is |
|---|---|---|
| `varied` | 75 | Worded the way people ask: "my dog is 60 pounds, is that going to be a problem?". 50 on the synthetic leases and 25 on real contracts. 9 need a calculation, 7 are follow-ups that only make sense in their conversation, and 15 have no answer in the document. |
| `templates` | 222 | The same 37 questions on each of the 6 synthetic leases. Used to compare search methods, where many similar cases are useful. |

The synthetic leases come from `build_leases.py`, which records every fact it
writes. The real contracts are five agreements that companies filed with the SEC
(transport, maintenance, consulting, sponsorship, hosting), taken from
[CUAD](https://www.atticusprojectai.org/cuad). They are not leases: they show how
the app copes with wording that nobody here wrote. Their page numbers are ours,
because CUAD has only the text.

Each question lists the facts that a right answer contains and the sentences of
the document it rests on. Tests check that these sentences are really there.

## What is measured

- **Search** (`retrieval.py`): do the passages contain every sentence that the
  answer rests on? Hybrid search against each of its halves. No language model.
- **Answers** (`answers.py`): the app's own code answers every question.
  - *Correct*: the answer contains the facts, or admits that the document
    doesn't say when it doesn't. Compared as text, so it is repeatable.
  - *Cites the right pages*: every cited page has one of the sentences.
  - *A second opinion*: another model than the one that answers judges whether
    the answer is right and backed by the passages. It is reported next to the
    score and never changes it.
- **Ways of answering** are compared on the same questions: the agent against a
  single search, and two versions of the answer prompt.

## How the scoring was checked

Every scored answer of the first full run was read, not only the wrong ones.
That found four mistakes in the answer key, which were corrected for all ways of
answering alike: one wrong answer had been accepted because it mentioned the right
number, and five right ones (to three questions) had been rejected. `report.py`
scores the saved answers again each time, so a correction needs no new run.

The answers of the first Gemini run were read too. The score was left as it is,
but two of the answers it accepts are debatable: one names a different clause than
expected (`sponsorship-4`), and one adds a wrong exception to a right answer
(`lease-5-1`).

The second answer prompt was written before these questions were first run, from
the mistakes on the generated set.

## Running it

```bash
cd backend
python -m evals.ingest                                     # index the documents
python -m evals.retrieval --out results/retrieval.json
python -m evals.answers --ways direct/v1 direct/v2 agent/v1 --out results/llama.json
python -m evals.report results/*.json --out results/REPORT.md
```

They use the app's settings, so `MODEL_PROVIDER` and `LLM_MODEL` decide what is
measured. On a free tier, add `--requests-per-minute`; a run that hits the daily
limit continues where it stopped when it is started again.

[`evals.yml`](../../.github/workflows/evals.yml) runs the search eval and the
live configuration on every pull request that touches the RAG code, and fails it
when a score is too low. The label `full-eval` compares every way of answering.

## What was tried and dropped

The varied questions showed that the word half of the hybrid search finds almost
nothing on its own, because PostgreSQL's `plainto_tsquery` wants every word of
the question in one passage. Two textbook fixes were measured with
`nomic-embed-text` on the 53 varied questions that have an answer and need no
earlier conversation:

| Hybrid search | everything found in the best 5 |
|---|---|
| as it is | 94% |
| matching any word instead of all of them | 85% |
| the `search_query:` and `search_document:` prefixes that the embedding model was trained with | 89% |
| both | 89% |

Neither helped, so the search stayed as it was. With 53 questions these gaps are
within the margin of error: this says that there is no reason to change it, not
that the alternatives are worse.

## What it doesn't show

- The times in the report are from GitHub's servers, which have no graphics card.
  Only their ratio says something.
- 75 questions give wide margins: at 85% correct, the 95% interval is about ±8
  points. Small differences between two ways of answering mean nothing here.
- The varied questions were written with an AI assistant that also worked on the
  app, not collected from users. Real users will ask things that nobody thought of.
- The leases are synthetic and the contracts are not leases. There is no labelled
  set of real residential leases here, and scanned pages aren't tested.
- The text comparison can miss a right answer in unusual words, or accept a wrong
  one that mentions the right number. The report lists every answer scored as
  wrong, so this can be checked.

## Licence of the contracts

`data/contracts.json` contains excerpts of the
[Contract Understanding Atticus Dataset](https://github.com/TheAtticusProject/cuad)
by The Atticus Project, licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes: spaces were
collapsed and the text was split into numbered pages. The questions are new.
