# backend/app/api/routes/chat.py

import json
import logging
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.lease import LeaseDocument
from app.rag.agent import cited_chunks, run_retrieval, stream_answer
from app.rag.llm import ModelBusyError
from app.services.demo import is_expired
from app.services.rate_limit import demo_quota_error

logger = logging.getLogger(__name__)

router = APIRouter()

# Close codes from 4000 up are free for applications to define. The frontend
# stops reconnecting when it sees this one.
LEASE_UNAVAILABLE = 4404


async def lease_is_ready(lease_id: UUID) -> bool:
    async with AsyncSessionLocal() as db:
        lease = (
            await db.execute(select(LeaseDocument).where(LeaseDocument.id == lease_id))
        ).scalar_one_or_none()
    return lease is not None and lease.status == "completed" and not is_expired(lease)


def parse_question(raw_message: str) -> str | None:
    """The question in a client message, or None if it isn't a usable one."""
    try:
        data = json.loads(raw_message)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("type") != "query":
        return None
    content = data.get("content")
    return content.strip() or None if isinstance(content, str) else None


async def answer_question(websocket: WebSocket, lease_id: UUID, question: str) -> None:
    state = await run_retrieval(lease_id, question)

    answer = ""
    async for token in stream_answer(state):
        answer += token
        await websocket.send_json({"type": "token", "content": token})

    # Send citations after streaming completes
    await websocket.send_json({
        "type": "citations",
        "data": [
            {"page_num": c.page, "snippet": c.text}
            for c in cited_chunks(answer, state.retrieved_chunks)
        ],
    })
    await websocket.send_json({"type": "done"})


@router.websocket("/ws/chat/{lease_id}")
async def websocket_chat(websocket: WebSocket, lease_id: UUID) -> None:
    """WebSocket endpoint for real-time chat with a lease using true LLM token streaming."""
    # CORS doesn't cover WebSockets, so other sites are turned away here.
    origin = websocket.headers.get("origin")
    if origin and origin not in settings.CORS_ORIGINS:
        await websocket.close(code=1008)
        return

    await websocket.accept()

    try:
        while True:
            question = parse_question(await websocket.receive_text())
            if question is None:
                continue

            if len(question) > settings.MAX_QUESTION_CHARS:
                problem = f"Please keep questions under {settings.MAX_QUESTION_CHARS} characters."
            elif not await lease_is_ready(lease_id):
                await websocket.send_json({
                    "type": "error",
                    "message": "This lease is no longer available. Please upload it again.",
                })
                await websocket.close(code=LEASE_UNAVAILABLE)
                return
            else:
                problem = await demo_quota_error(websocket, "question")

            if problem:
                await websocket.send_json({"type": "error", "message": problem})
                continue

            try:
                await answer_question(websocket, lease_id, question)
            except WebSocketDisconnect:
                raise
            except ModelBusyError:
                await websocket.send_json({
                    "type": "error",
                    "message": "The AI model is handling too many questions right now. "
                               "Please try again in a minute.",
                })
            except Exception:
                logger.exception("Failed to answer a question on lease %s", lease_id)
                await websocket.send_json({
                    "type": "error",
                    "message": "An internal error occurred. Please try again.",
                })
    except WebSocketDisconnect:
        logger.info("Client disconnected from lease %s", lease_id)
