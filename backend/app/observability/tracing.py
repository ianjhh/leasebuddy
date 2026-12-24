# backend/app/observability/tracing.py

"""What one question cost: model calls, tokens, time and money.

A trace is opened around a question and every model call made inside it adds
itself, so the agent's code doesn't have to pass anything around.
"""

import json
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from app.config import settings

logger = logging.getLogger("leasebuddy.trace")

PER_MILLION = 1_000_000


@dataclass
class ModelCall:
    step: str
    model: str
    input_tokens: int
    output_tokens: int
    duration_ms: int
    cost_usd: float
    estimated: bool = False  # The provider reported no usage, so tokens are a guess


@dataclass
class Trace:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    calls: list[ModelCall] = field(default_factory=list)
    started: float = field(default_factory=time.perf_counter)
    first_token_ms: int | None = None

    def elapsed_ms(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)

    def mark_first_token(self) -> None:
        if self.first_token_ms is None:
            self.first_token_ms = self.elapsed_ms()

    @property
    def model_calls(self) -> int:
        """Calls to the language model. Embeddings are priced but not counted here."""
        return sum(call.step != "embed" for call in self.calls)

    @property
    def input_tokens(self) -> int:
        return sum(call.input_tokens for call in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(call.output_tokens for call in self.calls)

    @property
    def cost_usd(self) -> float:
        return sum(call.cost_usd for call in self.calls)

    def log(self, **extra: object) -> None:
        """One JSON line per question. Never the question or the answer: leases are private."""
        logger.info(json.dumps({
            "trace_id": str(self.id),
            "total_ms": self.elapsed_ms(),
            "first_token_ms": self.first_token_ms,
            "model_calls": self.model_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "steps": [{"step": c.step, "ms": c.duration_ms} for c in self.calls],
            **extra,
        }))


_current: ContextVar[Trace | None] = ContextVar("current_trace", default=None)


@contextmanager
def start_trace() -> Iterator[Trace]:
    trace = Trace()
    token = _current.set(trace)
    try:
        yield trace
    finally:
        _current.reset(token)


def estimate_tokens(text: str) -> int:
    """About four characters a token in English. Only used when a provider reports nothing."""
    return max(1, len(text) // 4)


def record_call(
    step: str,
    started: float,
    *,
    input_tokens: int | None,
    output_tokens: int | None,
    input_text: str = "",
    output_text: str = "",
) -> None:
    trace = _current.get()
    if trace is None:
        return

    estimated = input_tokens is None
    tokens_in = estimate_tokens(input_text) if input_tokens is None else input_tokens
    if output_tokens is None:
        output_tokens = estimate_tokens(output_text) if output_text else 0

    if step == "embed":
        model, price_in, price_out = settings.EMBEDDING_MODEL, settings.EMBEDDING_PRICE_PER_M, 0.0
    else:
        model = settings.LLM_MODEL
        price_in, price_out = settings.LLM_INPUT_PRICE_PER_M, settings.LLM_OUTPUT_PRICE_PER_M

    trace.calls.append(ModelCall(
        step=step,
        model=model,
        input_tokens=tokens_in,
        output_tokens=output_tokens,
        duration_ms=round((time.perf_counter() - started) * 1000),
        cost_usd=(tokens_in * price_in + output_tokens * price_out) / PER_MILLION,
        estimated=estimated,
    ))
