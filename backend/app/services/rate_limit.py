# backend/app/services/rate_limit.py

import time
import uuid
from collections import deque

import redis.asyncio as redis
from starlette.requests import HTTPConnection

from app.config import settings

HOUR = 3600
DAY = 24 * HOUR


class RateLimiter:
    """
    Sliding-window limiter. Keeps its windows in Redis when REDIS_URL is set, and
    otherwise in this process, which is enough for a single instance but starts
    over when it restarts.
    """

    def __init__(self, redis_url: str) -> None:
        self._redis = (
            redis.from_url(redis_url, encoding="utf-8", decode_responses=True) if redis_url else None
        )
        self._hits: dict[str, deque[float]] = {}
        self._windows: dict[str, int] = {}
        self._next_cleanup = 0.0

    async def allow(self, key: str, max_requests: int, window_seconds: int) -> bool:
        """Count one request against `key`, unless its window is already full."""
        if self._redis is None:
            return self._allow_in_memory(key, max_requests, window_seconds)

        now = time.time()
        redis_key = f"rate_limit:{key}"
        member = f"{now}:{uuid.uuid4().hex}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(redis_key, 0, now - window_seconds)
            pipe.zadd(redis_key, {member: now})
            pipe.zcard(redis_key)
            pipe.expire(redis_key, window_seconds)
            results = await pipe.execute()
        if results[2] > max_requests:
            await self._redis.zrem(redis_key, member)
            return False
        return True

    def _allow_in_memory(self, key: str, max_requests: int, window_seconds: int) -> bool:
        now = time.monotonic()
        self._cleanup(now)
        hits = self._hits.setdefault(key, deque())
        self._windows[key] = window_seconds
        while hits and hits[0] <= now - window_seconds:
            hits.popleft()
        if len(hits) >= max_requests:
            return False
        hits.append(now)
        return True

    def _cleanup(self, now: float) -> None:
        """Forget idle visitors once a minute, so the dictionary can't grow forever."""
        if now < self._next_cleanup:
            return
        self._next_cleanup = now + 60
        for key in [k for k, h in self._hits.items() if not h or h[-1] <= now - self._windows[k]]:
            del self._hits[key], self._windows[key]


limiter = RateLimiter(settings.REDIS_URL)


def client_ip(connection: HTTPConnection) -> str:
    """The visitor's address, for HTTP requests and WebSockets alike."""
    if settings.CLIENT_IP_HEADER:
        trusted = connection.headers.get(settings.CLIENT_IP_HEADER)
        if trusted:
            return trusted.strip()
    forwarded_for = connection.headers.get("X-Forwarded-For")
    if forwarded_for:
        # Take the first IP (the original client) from the comma-separated list
        return forwarded_for.split(",")[0].strip()
    return connection.client.host if connection.client else "unknown"


async def demo_quota_error(connection: HTTPConnection, kind: str) -> str | None:
    """Why this visitor can't upload or ask right now, or None if they can."""
    if not settings.DEMO_MODE:
        return None
    if kind == "upload":
        per_ip, per_day = settings.DEMO_UPLOADS_PER_IP_PER_HOUR, settings.DEMO_UPLOADS_PER_DAY
    else:
        per_ip, per_day = settings.DEMO_QUESTIONS_PER_IP_PER_HOUR, settings.DEMO_QUESTIONS_PER_DAY

    if not await limiter.allow(f"{kind}:{client_ip(connection)}", per_ip, HOUR):
        return f"You've reached the demo's limit of {per_ip} {kind}s an hour. Please try again later."
    if not await limiter.allow(f"{kind}:all", per_day, DAY):
        return f"The demo has used up today's {kind}s. Please try again tomorrow."
    return None
