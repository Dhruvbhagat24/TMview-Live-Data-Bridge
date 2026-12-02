"""FastAPI HTTP wrapper exposing /search, /health, and internal /livez for Render."""

from __future__ import annotations

import math
import os
import threading
import time
import uuid
from collections import deque
from typing import Any

from fastapi import FastAPI, Request, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.handler import handle_request


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter for single-worker Render deploys."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def allow_request(self, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds) for the current sliding window."""
        if self._max_requests <= 0:
            return True, 0
        current = time.monotonic() if now is None else now
        cutoff = current - self._window_seconds
        with self._lock:
            while self._timestamps and self._timestamps[0] <= cutoff:
                self._timestamps.popleft()
            if len(self._timestamps) >= self._max_requests:
                retry_after = max(
                    1,
                    math.ceil(self._window_seconds - (current - self._timestamps[0])),
                )
                return False, retry_after
            self._timestamps.append(current)
            return True, 0

    def reset(self) -> None:
        """Clear recorded request timestamps (intended for test isolation)."""
        with self._lock:
            self._timestamps.clear()


def _parse_rate_limit(default: int = 12) -> int:
    raw = (os.getenv("SEARCH_RATE_LIMIT_PER_MINUTE") or "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
        return max(parsed, 1)
    except ValueError:
        return default


_SEARCH_RATE_LIMITER = SlidingWindowRateLimiter(max_requests=_parse_rate_limit(12))

app = FastAPI(
    title="Claw TMview Live Data Bridge",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def _to_apigw_v2_event(request: Request) -> dict[str, Any]:
    """Translate an incoming ASGI request into an API Gateway HTTP API v2.0 event."""
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    return {
        "version": "2.0",
        "rawPath": request.url.path,
        "requestContext": {
            "requestId": request_id,
            "stage": "$default",
            "http": {
                "method": request.method.upper(),
                "path": request.url.path,
            },
        },
        "queryStringParameters": dict(request.query_params),
    }


def _dispatch(request: Request) -> Response:
    """Invoke the shared synchronous handler and forward status, headers, and body."""
    result = handle_request(_to_apigw_v2_event(request), None)
    headers = dict(result.get("headers") or {})
    media_type = headers.pop("Content-Type", "application/json; charset=utf-8")
    return Response(
        content=result["body"],
        status_code=result["statusCode"],
        headers=headers,
        media_type=media_type,
    )


@app.exception_handler(StarletteHTTPException)
def handle_http_exception(request: Request, exc: StarletteHTTPException) -> Response:
    """Delegate 404/405 responses through the shared handler for consistent JSON errors."""
    if exc.status_code in {404, 405}:
        return _dispatch(request)
    return Response(
        content='{"error":{"code":"http_error","message":"Request could not be processed."}}',
        status_code=exc.status_code,
        media_type="application/json; charset=utf-8",
    )


@app.get("/livez")
def livez() -> Response:
    """Lightweight Render liveness probe that triggers zero proxy or TMview calls."""
    return Response(
        content='{"status":"live"}',
        status_code=200,
        headers={"Cache-Control": "no-store"},
        media_type="application/json; charset=utf-8",
    )


@app.get("/health")
def health(request: Request) -> Response:
    """Synchronous route delegating GET /health to the shared bridge handler."""
    return _dispatch(request)


@app.get("/search")
def search(request: Request) -> Response:
    """Synchronous route enforcing conservative rate limiting before delegating /search."""
    allowed, retry_after = _SEARCH_RATE_LIMITER.allow_request()
    if not allowed:
        return Response(
            content=(
                '{"error":{"code":"rate_limit_exceeded",'
                '"message":"Search rate limit exceeded. Please retry shortly."}}'
            ),
            status_code=429,
            headers={
                "Cache-Control": "no-store",
                "Retry-After": str(retry_after),
            },
            media_type="application/json; charset=utf-8",
        )
    return _dispatch(request)
