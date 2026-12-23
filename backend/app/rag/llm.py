# backend/app/rag/llm.py

"""The language model and embedding model behind one interface.

Local runs use Ollama through LlamaIndex. The hosted client covers the few calls
the app makes to an OpenAI-compatible API, with the same method names, so the
agent and the indexer don't need to know which one is in use.
"""

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from llama_index.embeddings.ollama import OllamaEmbedding
from llama_index.llms.ollama import Ollama

from app.config import settings
from app.observability.tracing import record_call

logger = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
EMBEDDING_BATCH_SIZE = 32


class ModelBusyError(Exception):
    """The model API's own usage limit is reached, and retrying didn't help."""


@dataclass
class Completion:
    text: str
    raw: dict[str, Any] | None = None


@dataclass
class CompletionDelta:
    delta: str
    raw: dict[str, Any] | None = None


def strip_code_fence(text: str) -> str:
    """Hosted models tend to wrap JSON answers in a ```json block."""
    match = re.fullmatch(r"\s*```[a-zA-Z]*\n(.*?)\n?```\s*", text, re.DOTALL)
    return match.group(1) if match else text


class HostedModels:
    """Chat and embedding calls to an OpenAI-compatible API."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=settings.HOSTED_BASE_URL.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.HOSTED_API_KEY}"},
            timeout=httpx.Timeout(60.0, connect=10.0),
            transport=transport,
        )

        self._next_slot = 0.0

    async def _wait_for_slot(self) -> None:
        """Space requests out evenly when the plan allows only so many a minute."""
        if not settings.HOSTED_REQUESTS_PER_MINUTE:
            return
        now = time.monotonic()
        slot = max(now, self._next_slot)
        self._next_slot = slot + 60 / settings.HOSTED_REQUESTS_PER_MINUTE
        await asyncio.sleep(slot - now)

    def _chat_payload(self, prompt: str, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": settings.LLM_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": stream,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if settings.HOSTED_REASONING_EFFORT:
            payload["reasoning_effort"] = settings.HOSTED_REASONING_EFFORT
        return payload

    async def _send(self, path: str, payload: dict[str, Any], stream: bool = False) -> httpx.Response:
        """POST with a short backoff, since free tiers answer 429 and 503 now and then."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self._wait_for_slot()
            request = self._client.build_request("POST", path, json=payload)
            response = await self._client.send(request, stream=stream)
            if response.is_success:
                return response
            await response.aread()
            await response.aclose()
            if response.status_code not in RETRY_STATUSES or attempt == MAX_ATTEMPTS:
                logger.error(
                    "Model API returned %s for %s: %s",
                    response.status_code, path, response.text[:500],
                )
                if response.status_code == 429:
                    raise ModelBusyError
                response.raise_for_status()
            await asyncio.sleep(2 ** (attempt - 1))
        raise AssertionError("unreachable")

    async def acomplete(self, prompt: str) -> Completion:
        response = await self._send("/chat/completions", self._chat_payload(prompt, stream=False))
        body = response.json()
        content = body["choices"][0]["message"].get("content") or ""
        return Completion(text=strip_code_fence(content), raw=body)

    async def astream_complete(self, prompt: str) -> AsyncIterator[CompletionDelta]:
        response = await self._send(
            "/chat/completions", self._chat_payload(prompt, stream=True), stream=True
        )

        async def deltas() -> AsyncIterator[CompletionDelta]:
            try:
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        return
                    event = json.loads(data)
                    choices = event.get("choices") or []
                    content = choices[0].get("delta", {}).get("content") if choices else None
                    if content or event.get("usage"):
                        yield CompletionDelta(delta=content or "", raw=event)
            finally:
                await response.aclose()

        return deltas()

    async def aget_text_embedding(self, text: str) -> list[float]:
        return (await self.aget_text_embedding_batch([text]))[0]

    async def aget_text_embedding_batch(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            batch = texts[start : start + EMBEDDING_BATCH_SIZE]
            response = await self._send("/embeddings", {
                "model": settings.EMBEDDING_MODEL,
                "input": batch,
                "dimensions": settings.VECTOR_DIMENSION,
            })
            rows = sorted(response.json()["data"], key=lambda row: row.get("index", 0))
            if len(rows) != len(batch):
                raise ValueError(f"Asked for {len(batch)} embeddings, got {len(rows)}")
            vectors.extend(row["embedding"] for row in rows)
        return vectors


llm: Any
embedding_model: Any

if settings.MODEL_PROVIDER == "hosted":
    llm = embedding_model = HostedModels()
else:
    llm = Ollama(
        model=settings.LLM_MODEL,
        base_url=settings.OLLAMA_BASE_URL,
        request_timeout=120.0,
        context_window=4096,
        additional_kwargs={"num_ctx": 4096},
    )
    embedding_model = OllamaEmbedding(
        model_name=settings.EMBEDDING_MODEL,
        base_url=settings.OLLAMA_BASE_URL,
    )


def _usage(raw: Any) -> tuple[int | None, int | None]:
    """Token counts from an OpenAI-style or an Ollama response, if it has them."""
    if not isinstance(raw, dict):
        return None, None
    usage = raw.get("usage")
    if isinstance(usage, dict):
        return usage.get("prompt_tokens"), usage.get("completion_tokens")
    return raw.get("prompt_eval_count"), raw.get("eval_count")


async def complete(prompt: str, step: str) -> str:
    """Ask the language model, and add the call to the current trace."""
    started = time.perf_counter()
    response = await llm.acomplete(prompt)
    text: str = response.text
    tokens_in, tokens_out = _usage(getattr(response, "raw", None))
    record_call(
        step, started,
        input_tokens=tokens_in, output_tokens=tokens_out, input_text=prompt, output_text=text,
    )
    return text


async def stream(prompt: str, step: str) -> AsyncIterator[str]:
    """Like `complete`, yielding the text as it arrives."""
    started = time.perf_counter()
    text = ""
    tokens_in: int | None = None
    tokens_out: int | None = None
    async for event in await llm.astream_complete(prompt):
        seen_in, seen_out = _usage(getattr(event, "raw", None))
        if seen_in is not None:  # Some providers repeat a running total, so keep the last one
            tokens_in, tokens_out = seen_in, seen_out
        if event.delta:
            text += event.delta
            yield event.delta
    record_call(
        step, started,
        input_tokens=tokens_in, output_tokens=tokens_out, input_text=prompt, output_text=text,
    )


async def embed_text(text: str) -> list[float]:
    started = time.perf_counter()
    vector: list[float] = await embedding_model.aget_text_embedding(text)
    record_call("embed", started, input_tokens=None, output_tokens=0, input_text=text)
    return vector


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed many texts, in batches where the provider supports it."""
    if isinstance(embedding_model, HostedModels):
        return await embedding_model.aget_text_embedding_batch(texts)
    return [await embedding_model.aget_text_embedding(text) for text in texts]
