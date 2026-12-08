"""HTTP transport client with timeouts, TLS verification, retries, and proxy enforcement."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import requests

from src.config import redact_proxy_url
from src.exceptions import (
    ConfigurationError,
    UpstreamAccessDeniedError,
    UpstreamConnectionError,
    UpstreamRateLimitError,
    UpstreamResponseError,
    UpstreamTimeoutError,
)

logger = logging.getLogger(__name__)


def _parse_retry_after(raw_value: str | None) -> int | None:
    if not raw_value:
        return None
    stripped = raw_value.strip()
    if stripped.isdigit():
        return int(stripped)
    return None


def _extract_media_type(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _is_json_media_type(media_type: str) -> bool:
    return media_type == "application/json" or media_type.endswith("+json")


class HttpClient:
    """Thin wrapper over requests.Session enforcing proxy routing, timeouts, and error mapping."""

    def __init__(
        self,
        *,
        connect_timeout: float = 5.0,
        read_timeout: float = 15.0,
        max_retries: int = 1,
        request_delay_seconds: float = 0.5,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._max_retries = max_retries
        self._request_delay_seconds = request_delay_seconds
        self._session = session or requests.Session()
        # Prevent environment HTTP_PROXY/HTTPS_PROXY variables from overriding explicit routes.
        self._session.trust_env = False
        self._sleep = sleep_fn
        self._has_sent_request = False
        self._state_lock = threading.Lock()

    def request_json(
        self,
        method: str,
        url: str,
        *,
        proxy_url: str | None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        require_proxy: bool = True,
        deadline_monotonic: float | None = None,
    ) -> dict[str, Any]:
        """Execute an HTTP request and return a validated JSON object."""
        if require_proxy and not proxy_url:
            raise ConfigurationError(
                "Outbound proxy configuration is required; direct egress fallback is disabled."
            )

        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
        safe_proxy = redact_proxy_url(proxy_url) if proxy_url else "direct"
        total_attempts = 1 + self._max_retries

        for attempt in range(1, total_attempts + 1):
            if deadline_monotonic is not None:
                remaining = deadline_monotonic - time.monotonic()
                if remaining < 1.0:
                    raise UpstreamTimeoutError(
                        "Execution time budget exhausted before upstream request."
                    )

            with self._state_lock:
                should_delay = self._has_sent_request and self._request_delay_seconds > 0
                self._has_sent_request = True
            if should_delay:
                if deadline_monotonic is not None and (
                    deadline_monotonic - time.monotonic()
                    <= self._request_delay_seconds + 1.0
                ):
                    raise UpstreamTimeoutError(
                        "Insufficient time budget remaining for retry delay."
                    )
                self._sleep(self._request_delay_seconds)

            connect_timeout = self._connect_timeout
            read_timeout = self._read_timeout
            if deadline_monotonic is not None:
                remaining = deadline_monotonic - time.monotonic()
                if remaining < 1.0:
                    raise UpstreamTimeoutError(
                        "Execution time budget exhausted before upstream request."
                    )
                connect_timeout = min(connect_timeout, max(0.5, remaining * 0.4))
                read_timeout = min(read_timeout, max(0.5, remaining - connect_timeout))

            try:
                response = self._session.request(
                    method=method.upper(),
                    url=url,
                    json=json_body,
                    headers=headers,
                    proxies=proxies,
                    timeout=(connect_timeout, read_timeout),
                    verify=True,
                    allow_redirects=False,
                )
            except requests.exceptions.Timeout as exc:
                logger.warning(
                    "Upstream request timed out (attempt %d/%d, proxy=%s)",
                    attempt,
                    total_attempts,
                    safe_proxy,
                )
                if attempt < total_attempts:
                    continue
                raise UpstreamTimeoutError() from exc
            except requests.exceptions.SSLError as exc:
                logger.error("TLS verification failed (proxy=%s)", safe_proxy)
                raise UpstreamConnectionError(
                    "TLS verification failed during upstream/proxy request."
                ) from exc
            except requests.exceptions.RequestException as exc:
                logger.warning(
                    "Upstream/proxy connection failure (attempt %d/%d, proxy=%s, err=%s)",
                    attempt,
                    total_attempts,
                    safe_proxy,
                    type(exc).__name__,
                )
                if attempt < total_attempts:
                    continue
                raise UpstreamConnectionError() from exc

            if 300 <= response.status_code < 400:
                logger.warning(
                    "Upstream returned unexpected redirect HTTP %d (proxy=%s)",
                    response.status_code,
                    safe_proxy,
                )
                raise UpstreamResponseError(
                    f"Upstream returned unexpected redirect HTTP {response.status_code}."
                )

            if response.status_code == 403:
                logger.warning("Upstream returned HTTP 403 (proxy=%s)", safe_proxy)
                raise UpstreamAccessDeniedError()

            if response.status_code == 429:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                logger.warning(
                    "Upstream returned HTTP 429 (proxy=%s, retry_after=%s)",
                    safe_proxy,
                    retry_after,
                )
                raise UpstreamRateLimitError(retry_after=retry_after)

            if response.status_code >= 500:
                logger.warning(
                    "Upstream returned HTTP %d (attempt %d/%d, proxy=%s)",
                    response.status_code,
                    attempt,
                    total_attempts,
                    safe_proxy,
                )
                if attempt < total_attempts:
                    continue
                raise UpstreamResponseError(
                    f"Upstream returned server error HTTP {response.status_code}."
                )

            if response.status_code >= 400:
                raise UpstreamResponseError(
                    f"Upstream returned unexpected HTTP {response.status_code}."
                )

            media_type = _extract_media_type(response.headers.get("Content-Type"))
            if not _is_json_media_type(media_type):
                raise UpstreamResponseError(
                    f"Expected JSON response from upstream, got '{media_type or 'missing'}'."
                )

            try:
                parsed = response.json()
            except ValueError as exc:
                raise UpstreamResponseError("Upstream returned invalid JSON.") from exc

            if not isinstance(parsed, dict):
                raise UpstreamResponseError("Upstream JSON response must be an object.")

            return parsed

        raise UpstreamConnectionError()
