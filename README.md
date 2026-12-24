<div align="center">

# LeaseBuddy

**Ask questions about a lease and get answers with the page they come from.**

### [Try the live demo](https://ianhusin.com/#leasebuddy)

[![CI](https://github.com/ianjhh/leasebuddy/actions/workflows/ci.yml/badge.svg)](https://github.com/ianjhh/leasebuddy/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white)

<img src="assets/screenshot.jpg" width="760" alt="The chat after a question about paying rent late. Asked 'and if my check bounces?', it answers that a returned payment costs $25, names page 3, and shows the time, model calls and cost of the answer.">

</div>

Leases are long and written for lawyers. LeaseBuddy lets a tenant upload one and ask "my dog is 60 pounds, is that a problem?". The answer comes only from the document, names the page, and is "I cannot find this in the lease" when the lease doesn't say.

The demo has a sample lease, so there is nothing to upload. Its server sleeps when nobody uses it, and then takes about a minute to start.

## How well it works

75 questions, worded the way people ask, on 6 synthetic leases and 5 real contracts. The document doesn't answer 15 of them. This is the configuration of the live demo, Gemini 3.1 Flash-Lite:

| | |
| --- | --- |
| Correct | **97%** (73 of 75; 95% confidence interval 91–99%) |
| Admits that the document doesn't say | **15 of 15** |
| Cites the right pages, and only those | **88%** (53 of 60) |
| Median time per question | **0.9 s** |
| Cost per 1,000 questions, at list price | **$0.64** |

A second model, which judged the same answers without seeing the score, found 96% correct. In both wrong answers the search missed the clause and the app said that it couldn't find it.

### Why it doesn't use an agent

The first version was a LangGraph agent that checked its own search and tried again. I compared it with a single search, using Llama 3.1 8B:

| | Agent, first prompt | One search, first prompt | **One search, new prompt** |
| --- | --- | --- | --- |
| Correct | 71% (60–80%) | 76% (65–84%) | **89%** (80–94%) |
| Wrongly says it can't find it | 18% | 18% | **2%** |
| Cites the right pages, and only those | 53% | 55% | **57%** |
| Model calls per question | 3.8 | 1.1 | **1.1** |

- **The agent wasn't worth it.** It took 3.4 times the model calls and found the right passages no more often. It is still there as a setting. The comparison hasn't been repeated on Gemini.
- **The prompt was the problem.** The passages were nearly always right (95%), but the model said "I cannot find this" when the lease used other words than the question. A prompt written for that failure fixed 13 questions and broke 3.

The questions are mostly about synthetic leases, so expect less on messy real ones. Every wrong answer is in the [full report](backend/results/REPORT.md), and [`backend/evals`](backend/evals) explains the method and what it doesn't show.

## How it works

```mermaid
flowchart LR
    UI["Next.js chat"] <-->|"WebSocket,<br/>streamed tokens"| API["FastAPI"]
    API --> F["Rewrite follow-ups<br/>as full questions"] --> S["Find passages:<br/>one search, or the agent"] --> G["Answer with<br/>page numbers"]
    S <--> PG[("PostgreSQL<br/>pgvector + full text")]
    G --> T["Trace: time, tokens,<br/>cost, rating"]
```

- **Hybrid search.** One SQL query ranks a lease's passages by meaning (pgvector) and by words (full-text search) and merges both rankings with Reciprocal Rank Fusion. There is no approximate vector index on purpose: every search is limited to one lease, where comparing with every passage is exact and takes milliseconds.
- **One search, or an agent.** By default the app searches once with the question itself. With `RAG_STRATEGY=agent`, a LangGraph agent picks keywords, judges the result and searches again if it isn't relevant.
- **Follow-up questions.** "And if my check bounces?" is rewritten with the last three turns before searching.
- **Tracing.** Every question records its model calls, tokens, cost and time, never its text. Each answer shows them, `/api/stats` sums them up, and visitors can rate answers.
- **One interface for the models.** Ollama on your own machine, or any OpenAI-compatible API. The live demo uses Gemini 3.1 Flash-Lite.

**Documents** are processed in one of two ways:

| | Where | Reads scans | Used by |
| --- | --- | --- | --- |
| `DEMO_MODE=true` | inside the API | no | the live demo and local development |
| `DEMO_MODE=false` | AWS: S3 → Step Functions → Lambda → Textract | yes | nothing at the moment |

The AWS pipeline is defined in [`infra/aws/template.yaml`](infra/aws/template.yaml). A test follows its state machine through the real handlers and a real PostgreSQL, with stand-ins for S3 and Textract. It has not been deployed to an AWS account since it was rewritten.

## Limits

- It is not legal advice, and it can be wrong. Check the page it names.
- Questions about the whole document, such as "is anything unusual in this lease?", don't work well, because it reads only the five best passages.
- The demo keeps its rate limits in memory, so they start over when the server restarts.
- There are no user accounts. Whoever has the link to an uploaded lease can ask about it until it is deleted, after an hour at most.

## Run it yourself

With Docker, everything runs locally and nothing leaves your machine:

```bash
git clone https://github.com/ianjhh/leasebuddy.git
cd leasebuddy
make up        # http://localhost:3000
make models    # downloads Llama 3.1 8B and nomic-embed-text, about 5 GB
```

To work on the code, start only the services and run the rest yourself. This needs Python 3.11 with [Poetry](https://python-poetry.org), and [Bun](https://bun.sh).

```bash
cp .env.example .env
make services models

cd backend && poetry install
poetry run uvicorn app.main:app --reload     # also creates and updates the tables

cd frontend && bun install && bun dev        # in a second terminal
```

`make test` runs what CI runs: linting, type checks and tests. The tests need the database from `make services`.

### Deploying

<details>
<summary><b>The demo, on Render and Neon (free)</b></summary>

1. Create a free [Neon](https://neon.com) project in AWS US West 2 (Oregon), the region in [`render.yaml`](render.yaml), and copy its connection string with **Connection pooling** turned off.
2. Create a Gemini API key. Google may use free-tier content to improve its products, so use a key with billing enabled if visitors might upload real leases.
3. In Render, choose **New > Blueprint**, pick this repository, and enter both values when asked.
4. Check the two URLs that Render assigns. If either differs from the one in `render.yaml`, update it there and push.

Uploads and questions are limited per visitor and per day by the `DEMO_*` settings in [`config.py`](backend/app/config.py). Set a spending cap with the model provider too.

To serve the frontend from a folder of another site, build it as static files and copy `frontend/out` there. Add the site to `CORS_ORIGINS`.

```bash
cd frontend
BASE_PATH=/leasebuddy NEXT_PUBLIC_API_URL=https://leasebuddy-api.onrender.com/api bun run build:static
```

</details>

<details>
<summary><b>The document pipeline, on AWS</b></summary>

This needs the [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Docker, and a database that Lambda can reach. AWS charges for Textract and the other services.

```bash
sam build --template infra/aws/template.yaml
sam deploy --guided --capabilities CAPABILITY_IAM
```

Put the two outputs in the API's `S3_BUCKET_NAME` and `STEP_FUNCTION_ARN`, attach the policy to its AWS user or role, and set `DEMO_MODE=false`.

</details>

## Where things are

```
backend/app/rag/             the agent, search, prompts and model client
backend/app/observability/   tracing, cost and statistics
backend/app/api/             routes: upload, chat, feedback
backend/evals/               the questions, and the scripts that score the answers
backend/results/             the latest evaluation results
backend/tests/               unit tests, and integration tests on PostgreSQL
frontend/src/                the upload page and the chat
lambdas/  infra/             the AWS pipeline and Docker Compose
```

## Licence

[MIT](LICENSE). The contracts in the evaluation set are from [CUAD](https://github.com/TheAtticusProject/cuad), under CC BY 4.0.

Built by [Ian Joseph Husin](https://ianhusin.com), with an AI coding assistant.
