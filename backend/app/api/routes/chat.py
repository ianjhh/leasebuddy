# backend/app/api/routes/chat.py

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.lease import LeaseDocument
from app.observability.store import save_trace
from app.observability.tracing import start_trace
from app.rag.agent import Turn, cited_chunks, find_context, is_refusal, stream_answer
from app.rag.llm import ModelBusyError
from app.services.demo import is_expired
from app.services.rate_limit import demo_quota_error

logger = logging.getLogger(__name__)

router = APIRouter()

# Close codes from 4000 up are free for applications to define. The frontend
# stops reconnecting when it sees this one.
LEASE_UNAVAILABLE = 4404

MAX_HISTORY_ANSWER_CHARS = 1500


class QueryMessage(BaseModel):
    """A question from the browser, with the conversation so far.

    The browser keeps the conversation, so that a dropped connection or a
    restarted server doesn't lose it.
    """

    content: str
    history: list[Turn] = Field(default_factory=list)


def parse_message(raw_message: str) -> QueryMessage | None:
    """The question in a client message, or None if it isn't a usable one."""
    try:
        data = json.loads(raw_message)
        if not isinstance(data, dict) or data.get("type") != "query":
            return None
        message = QueryMessage.model_validate(data)
    except (json.JSONDecodeError, ValidationError):
        return None
    message.content = message.content.strip()
    return message if message.content else None


def recent_history(message: QueryMessage) -> list[Turn]:
    """The last few turns, cut to size: whatever is sent here is paid for."""
    turns = message.history[-settings.MAX_HISTORY_TURNS:] if settings.MAX_HISTORY_TURNS else []
    return [
        Turn(
            question=turn.question[:settings.MAX_QUESTION_CHARS],
            answer=turn.answer[:MAX_HISTORY_ANSWER_CHARS],
        )
        for turn in turns
    ]


async def lease_is_ready(lease_id: UUID) -> bool:
    async with AsyncSessionLocal() as db:
        lease = await db.scalar(select(LeaseDocument).where(LeaseDocument.id == lease_id))
    return lease is not None and lease.status == "completed" and not is_expired(lease)


async def answer_question(websocket: WebSocket, lease_id: UUID, message: QueryMessage) -> None:
    """Stream one answer, then its sources and what it took. Failures are explained, not raised."""
    outcome, searches = "error", 0
    with start_trace() as trace:
        try:
            state = await find_context(lease_id, message.content, recent_history(message))
            searches = state.searches

            answer = ""
            async for token in stream_answer(state):
                trace.mark_first_token()
                answer += token
                await websocket.send_json({"type": "token", "content": token})

            await websocket.send_json({
                "type": "citations",
                "data": [
                    {"page_num": c.page, "snippet": c.text}
                    for c in cited_chunks(answer, state.retrieved_chunks)
                ],
            })
            outcome = "refused" if is_refusal(answer) else "answered"
        except WebSocketDisconnect:
            outcome = "abandoned"
            raise
        except ModelBusyError:
            outcome = "busy"
            await send_error(websocket, "The AI model is handling too many questions right now. "
                                        "Please try again in a minute.")
        except Exception:
            logger.exception("Failed to answer a question on lease %s", lease_id)
            await send_error(websocket, "An internal error occurred. Please try again.")
        finally:
            await save_trace(trace, outcome, searches)

        if outcome in ("answered", "refused"):
            await websocket.send_json({
                "type": "done",
                "trace": {
                    "id": str(trace.id),
                    "total_ms": trace.elapsed_ms(),
                    "model_calls": trace.model_calls,
                    "cost_usd": round(trace.cost_usd, 6),
                },
            })


async def send_error(websocket: WebSocket, message: str) -> None:
    payload: dict[str, Any] = {"type": "error", "message": message}
    await websocket.send_json(payload)


@router.websocket("/ws/chat/{lease_id}")
async def websocket_chat(websocket: WebSocket, lease_id: UUID) -> None:
    """Chat with a lease: one JSON message per question, answered token by token."""
    # CORS doesn't cover WebSockets, so other sites are turned away here.
    origin = websocket.headers.get("origin")
    if origin and origin not in settings.CORS_ORIGINS:
        await websocket.close(code=1008)
        return

    await websocket.accept()

    try:
        while True:
            message = parse_message(await websocket.receive_text())
            if message is None:
                continue

            if len(message.content) > settings.MAX_QUESTION_CHARS:
                await send_error(
                    websocket, f"Please keep questions under {settings.MAX_QUESTION_CHARS} characters."
                )
                continue

            if not await lease_is_ready(lease_id):
                await send_error(
                    websocket, "This lease is no longer available. Please upload it again."
                )
                await websocket.close(code=LEASE_UNAVAILABLE)
                return

            quota_error = await demo_quota_error(websocket, "question")
            if quota_error:
                await send_error(websocket, quota_error)
                continue

            await answer_question(websocket, lease_id, message)
    except WebSocketDisconnect:
        logger.info("Client disconnected from lease %s", lease_id)
