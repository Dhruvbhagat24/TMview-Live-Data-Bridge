"""AWS Lambda HTTP API v2.0 handler for /search and /health endpoints."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import replace
from typing import Any

from src.adapters.base import TrademarkSearchAdapter
from src.adapters.tmview import TMviewAdapter, validate_search_input
from src.config import AppConfig
from src.exceptions import (
    BridgeError,
    MethodNotAllowedError,
    NotFoundError,
    UpstreamRateLimitError,
)
from src.services.http_client import HttpClient
from src.services.proxy import ProxyManager, fetch_egress_ip

logger = logging.getLogger(__name__)

_PROXY_MANAGER_CACHE: dict[tuple[tuple[str, ...], str], ProxyManager] = {}
_PROXY_MANAGER_LOCK = threading.Lock()


def _configure_logging(level_name: str) -> None:
    root_logger = logging.getLogger()
    level = getattr(logging, level_name.upper(), logging.INFO)
    if not root_logger.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
    else:
        root_logger.setLevel(level)


def _get_proxy_manager(config: AppConfig) -> ProxyManager:
    cache_key = (config.proxy_urls, config.proxy_rotation_strategy)
    with _PROXY_MANAGER_LOCK:
        manager = _PROXY_MANAGER_CACHE.get(cache_key)
        if manager is None:
            manager = ProxyManager.from_config(config)
            _PROXY_MANAGER_CACHE[cache_key] = manager
        return manager


def _json_response(
    status_code: int,
    payload: dict[str, Any],
    *,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
    }
    if extra_headers:
        headers.update(extra_headers)
    return {
        "statusCode": status_code,
        "headers": headers,
        "body": json.dumps(payload, ensure_ascii=False),
    }


def _extract_request_details(
    event: dict[str, Any], context: Any
) -> tuple[str, str, dict[str, Any], str]:
    request_context = event.get("requestContext") or {}
    http_info = request_context.get("http") or {}

    method = str(
        http_info.get("method") or event.get("httpMethod") or "GET"
    ).strip().upper()

    raw_path = str(
        event.get("rawPath") or http_info.get("path") or event.get("path") or "/"
    ).strip()

    stage = request_context.get("stage")
    if isinstance(stage, str) and stage and stage != "$default":
        prefix = f"/{stage}"
        if raw_path == prefix:
            raw_path = "/"
        elif raw_path.startswith(f"{prefix}/"):
            raw_path = raw_path[len(prefix):]

    normalized_path = raw_path.rstrip("/") or "/"

    query_params = event.get("queryStringParameters")
    if not isinstance(query_params, dict):
        query_params = {}

    request_id = (
        request_context.get("requestId")
        or getattr(context, "aws_request_id", None)
        or "local"
    )
    return method, normalized_path, query_params, str(request_id)


def handle_request(
    event: dict[str, Any],
    context: Any = None,
    *,
    config: AppConfig | None = None,
    proxy_manager: ProxyManager | None = None,
    http_client: HttpClient | None = None,
    adapter: TrademarkSearchAdapter | None = None,
) -> dict[str, Any]:
    """Route and process an API Gateway HTTP API v2.0 request."""
    started_at = time.monotonic()
    method, path, query_params, request_id = _extract_request_details(event, context)

    try:
        if path not in {"/search", "/health"}:
            raise NotFoundError()

        if method != "GET":
            raise MethodNotAllowedError()

        active_config = config or AppConfig.from_env()
        _configure_logging(active_config.log_level)

        deadline = started_at + active_config.total_budget_seconds
        get_remaining_ms = getattr(context, "get_remaining_time_in_millis", None)
        if callable(get_remaining_ms):
            try:
                remaining_s = float(get_remaining_ms()) / 1000.0
                if remaining_s > 2.0:
                    deadline = min(deadline, time.monotonic() + remaining_s - 2.0)
            except (TypeError, ValueError):
                pass

        active_client = http_client or HttpClient(
            connect_timeout=active_config.connect_timeout,
            read_timeout=active_config.read_timeout,
            max_retries=active_config.max_retries,
            request_delay_seconds=active_config.request_delay_seconds,
        )

        if path == "/health":
            active_proxy_manager = proxy_manager or _get_proxy_manager(active_config)
            route = active_proxy_manager.select_route()
            egress_ip = fetch_egress_ip(
                active_client,
                active_config.ip_echo_url,
                route,
                deadline_monotonic=deadline,
            )
            duration_ms = round((time.monotonic() - started_at) * 1000, 1)
            logger.info(
                "request_id=%s route=%s status=200 duration_ms=%s",
                request_id,
                path,
                duration_ms,
            )
            return _json_response(200, {"status": "ok", "egress_ip": egress_ip})

        # /search: validate inputs before selecting a proxy or making upstream requests.
        raw_query = query_params.get("q")
        raw_page = query_params.get("page")
        cleaned_query, validated_page = validate_search_input(
            raw_query,
            raw_page,
            max_query_length=active_config.max_query_length,
        )

        active_proxy_manager = proxy_manager or _get_proxy_manager(active_config)
        route = active_proxy_manager.select_route()
        if adapter is not None:
            search_result = adapter.search(
                cleaned_query,
                validated_page,
                proxy_url=route.url,
            )
        else:
            active_adapter = TMviewAdapter(
                config=active_config,
                http_client=active_client,
            )
            search_result = active_adapter.search(
                cleaned_query,
                validated_page,
                proxy_url=route.url,
                deadline_monotonic=deadline,
            )
        egress_ip = fetch_egress_ip(
            active_client,
            active_config.ip_echo_url,
            route,
            deadline_monotonic=deadline,
        )
        final_result = replace(search_result, egress_ip=egress_ip)
        duration_ms = round((time.monotonic() - started_at) * 1000, 1)
        logger.info(
            "request_id=%s route=%s status=200 result_count=%d duration_ms=%s",
            request_id,
            path,
            final_result.count,
            duration_ms,
        )
        return _json_response(200, final_result.to_dict())

    except BridgeError as exc:
        duration_ms = round((time.monotonic() - started_at) * 1000, 1)
        logger.warning(
            "request_id=%s route=%s status=%d error_code=%s duration_ms=%s",
            request_id,
            path,
            exc.status_code,
            exc.error_code,
            duration_ms,
        )
        extra_headers: dict[str, str] = {}
        if isinstance(exc, MethodNotAllowedError):
            extra_headers["Allow"] = "GET"
        if isinstance(exc, UpstreamRateLimitError) and exc.retry_after is not None:
            extra_headers["Retry-After"] = str(exc.retry_after)
        return _json_response(
            exc.status_code,
            {"error": {"code": exc.error_code, "message": exc.message}},
            extra_headers=extra_headers or None,
        )
    # Top-level Lambda boundary prevents leaking tracebacks or secrets to callers.
    except Exception as exc:  # noqa: BLE001
        duration_ms = round((time.monotonic() - started_at) * 1000, 1)
        logger.error(
            "request_id=%s route=%s status=500 error_code=internal_error exc_type=%s duration_ms=%s",
            request_id,
            path,
            type(exc).__name__,
            duration_ms,
        )
        return _json_response(
            500,
            {
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected internal error occurred.",
                }
            },
        )


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """AWS Lambda entrypoint for API Gateway HTTP API v2.0."""
    return handle_request(event, context)
