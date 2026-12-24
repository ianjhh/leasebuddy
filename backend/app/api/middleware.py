# backend/app/api/middleware.py

import logging
import time

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from app.config import settings
from app.services.rate_limit import client_ip, limiter

logger = logging.getLogger(__name__)

MULTIPART_OVERHEAD_BYTES = 64 * 1024

class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """
    Turns away oversized requests by their Content-Length, before the body is
    received. The upload route checks the file itself, but only once it has arrived.
    """
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        content_length = request.headers.get("Content-Length", "")
        limit = settings.max_upload_bytes
        if content_length.isdigit() and int(content_length) > limit + MULTIPART_OVERHEAD_BYTES:
            return JSONResponse(
                status_code=413,
                content={"detail": f"File too large. Maximum size is {limit // (1024 * 1024)}MB."}
            )
        return await call_next(request)

class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs every incoming request and how long it took to process."""
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start_time = time.time()
        logger.info("Incoming Request: %s %s", request.method, request.url.path)
        
        response = await call_next(request)
        
        process_time = time.time() - start_time
        logger.info("Completed Request: %s %s in %.4f secs", request.method, request.url.path, process_time)
        response.headers["X-Process-Time"] = str(process_time)
        return response

class SimpleRateLimitMiddleware(BaseHTTPMiddleware):
    """
    Sliding-window rate limiter.
    Allows at most `max_requests` requests per `window_seconds` per client IP.
    Only sees HTTP requests; the chat WebSocket applies its own limits.
    """
    def __init__(self, app: ASGIApp, max_requests: int = 60, window_seconds: int = 60) -> None:
        super().__init__(app)
        self.max_requests = max_requests
        self.window_seconds = window_seconds

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not await limiter.allow(client_ip(request), self.max_requests, self.window_seconds):
            return JSONResponse(
                status_code=429,
                content={"detail": f"Rate limit exceeded. Max {self.max_requests} requests per {self.window_seconds}s."}
            )

        return await call_next(request)
