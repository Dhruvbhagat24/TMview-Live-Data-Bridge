"""FastAPI HTTP wrapper exposing /search and /health over the shared Lambda handler."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI, Request, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.handler import handle_request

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


@app.get("/health")
def health(request: Request) -> Response:
    """Synchronous route delegating GET /health to the shared bridge handler."""
    return _dispatch(request)


@app.get("/search")
def search(request: Request) -> Response:
    """Synchronous route delegating GET /search to the shared bridge handler."""
    return _dispatch(request)
