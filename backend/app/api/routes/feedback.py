# backend/app/api/routes/feedback.py

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.observability import store

router = APIRouter()


class Feedback(BaseModel):
    trace_id: uuid.UUID
    helpful: bool


@router.post("/feedback", status_code=204)
async def give_feedback(feedback: Feedback) -> None:
    """Rate an answer. The trace id comes with the answer's last message."""
    if not await store.save_feedback(feedback.trace_id, feedback.helpful):
        raise HTTPException(status_code=404, detail="Answer not found.")


@router.get("/stats")
async def get_stats() -> dict[str, Any]:
    """Speed, cost, refusals and ratings over the last 30 days."""
    return await store.get_stats()
