"""Outbound proxy selection, rotation, and paired egress IP verification."""

from __future__ import annotations

import ipaddress
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass

from src.config import AppConfig, redact_proxy_url, validate_proxy_url
from src.exceptions import ConfigurationError, UpstreamResponseError
from src.services.http_client import HttpClient


@dataclass(frozen=True)
class ProxyRoute:
    """Represents one selected outbound proxy route without exposing secrets in repr."""

    url: str
    route_index: int
    session_id: str | None = None

    @property
    def redacted_url(self) -> str:
        """Return proxy URL with credentials masked."""
        return redact_proxy_url(self.url)

    def __repr__(self) -> str:
        return (
            f"ProxyRoute(url={self.redacted_url!r}, "
            f"route_index={self.route_index!r}, "
            f"session_id={self.session_id!r})"
        )


class ProxyManager:
    """Configuration-driven proxy selector supporting multi-proxy and session rotation."""

    def __init__(
        self,
        proxy_urls: tuple[str, ...] | list[str],
        *,
        strategy: str = "round_robin",
        session_id_factory: Callable[[], str] | None = None,
    ) -> None:
        if not proxy_urls:
            raise ConfigurationError(
                "No outbound proxy configured. Set PROXY_URLS or PROXY_URL."
            )
        self._routes: tuple[str, ...] = tuple(validate_proxy_url(url) for url in proxy_urls)
        if strategy not in {"round_robin", "random"}:
            raise ConfigurationError(
                "Proxy rotation strategy must be 'round_robin' or 'random'."
            )
        self._strategy = strategy
        self._session_id_factory = session_id_factory or (lambda: secrets.token_hex(6))
        self._lock = threading.Lock()
        self._next_index = 0

    @classmethod
    def from_config(cls, config: AppConfig) -> ProxyManager:
        """Create a ProxyManager from validated AppConfig."""
        return cls(
            config.proxy_urls,
            strategy=config.proxy_rotation_strategy,
        )

    @property
    def route_count(self) -> int:
        """Return number of configured proxy endpoints."""
        return len(self._routes)

    def select_route(self) -> ProxyRoute:
        """Select one authorised proxy route for a single logical request."""
        if len(self._routes) == 1:
            index = 0
        elif self._strategy == "random":
            index = secrets.randbelow(len(self._routes))
        else:
            with self._lock:
                index = self._next_index
                self._next_index = (self._next_index + 1) % len(self._routes)

        template = self._routes[index]
        session_id: str | None = None
        if "{session}" in template:
            session_id = self._session_id_factory()
            resolved_url = template.replace("{session}", session_id)
        else:
            resolved_url = template

        return ProxyRoute(url=resolved_url, route_index=index, session_id=session_id)


def fetch_egress_ip(
    http_client: HttpClient,
    ip_echo_url: str,
    route: ProxyRoute,
    *,
    deadline_monotonic: float | None = None,
) -> str:
    """Query the IP-echo service via the selected proxy route and validate IPv4/IPv6."""
    payload = http_client.request_json(
        "GET",
        ip_echo_url,
        proxy_url=route.url,
        require_proxy=True,
        deadline_monotonic=deadline_monotonic,
    )
    raw_ip = payload.get("ip")
    if not isinstance(raw_ip, str) or not raw_ip.strip():
        raise UpstreamResponseError("IP-echo response missing a valid 'ip' string.")

    try:
        parsed_ip = ipaddress.ip_address(raw_ip.strip())
    except ValueError as exc:
        raise UpstreamResponseError("IP-echo service returned an invalid IP address.") from exc

    return str(parsed_ip)
