"""Staying inside a free tier's limits."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.rag.llm import ModelBusyError

T = TypeVar("T")

MINUTE = 65.0  # And a little, because the provider's minute isn't ours


class QuotaUsedUpError(Exception):
    """Still refused after waiting a few minutes, so it's the daily limit."""


async def patiently(call: Callable[[], Awaitable[T]], waits: int = 3) -> T:
    """Try again a minute later when the model API says it had enough for now."""
    for _ in range(waits):
        try:
            return await call()
        except ModelBusyError:
            print(f"  usage limit reached, waiting {MINUTE:.0f} s", flush=True)
            await asyncio.sleep(MINUTE)
    try:
        return await call()
    except ModelBusyError:
        raise QuotaUsedUpError from None
