# backend/app/observability/store.py

import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import case, func, select, update

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.lease import QuestionTrace, utc_now
from app.observability.tracing import Trace

logger = logging.getLogger(__name__)

STATS_DAYS = 30


async def save_trace(trace: Trace, outcome: str, searches: int) -> None:
    """Keep a trace for the statistics. Never worth failing an answer over."""
    trace.log(outcome=outcome, searches=searches)
    try:
        async with AsyncSessionLocal() as db:
            db.add(QuestionTrace(
                id=trace.id,
                outcome=outcome,
                model=settings.LLM_MODEL,
                strategy=settings.RAG_STRATEGY,
                prompt_version=settings.ANSWER_PROMPT,
                searches=searches,
                model_calls=trace.model_calls,
                input_tokens=trace.input_tokens,
                output_tokens=trace.output_tokens,
                cost_usd=trace.cost_usd,
                first_token_ms=trace.first_token_ms,
                total_ms=trace.elapsed_ms(),
            ))
            await db.commit()
    except Exception:
        logger.exception("Failed to save trace %s", trace.id)


async def save_feedback(trace_id: uuid.UUID, helpful: bool) -> bool:
    """Record a thumbs up or down. False if there is no such answer."""
    async with AsyncSessionLocal() as db:
        updated = await db.scalar(
            update(QuestionTrace)
            .where(QuestionTrace.id == trace_id)
            .values(helpful=helpful)
            .returning(QuestionTrace.id)
        )
        await db.commit()
    return updated is not None


async def get_stats() -> dict[str, Any]:
    """Totals for the last 30 days. Only sums and percentiles, nothing per visitor."""
    t = QuestionTrace
    finished = t.outcome.in_(("answered", "refused"))

    def percentile(fraction: float, column: Any) -> Any:
        return func.percentile_cont(fraction).within_group(column).filter(finished)

    def count(condition: Any) -> Any:
        return func.count(case((condition, 1)))

    query = select(
        func.count().label("questions"),
        count(t.outcome == "refused").label("refused"),
        count(t.outcome.in_(("busy", "error"))).label("failed"),
        percentile(0.5, t.first_token_ms).label("first_token_p50_ms"),
        percentile(0.5, t.total_ms).label("total_p50_ms"),
        percentile(0.95, t.total_ms).label("total_p95_ms"),
        func.avg(t.model_calls).filter(finished).label("model_calls_avg"),
        func.avg(t.cost_usd).filter(finished).label("cost_avg_usd"),
        count(t.helpful.is_(True)).label("helpful"),
        count(t.helpful.is_(False)).label("not_helpful"),
    ).where(t.created_at > utc_now() - timedelta(days=STATS_DAYS))

    async with AsyncSessionLocal() as db:
        row = (await db.execute(query)).one()
    return {
        "days": STATS_DAYS,
        "model": settings.LLM_MODEL,
        "strategy": settings.RAG_STRATEGY,
        **{
            key: value if value is None or isinstance(value, int) else round(float(value), 6)
            for key, value in row._mapping.items()
        },
    }
