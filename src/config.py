"""Environment-driven configuration and credential redaction helpers."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from src.exceptions import ConfigurationError

_SECRET_CACHE: dict[str, tuple[str, ...]] = {}
_SECRET_CACHE_LOCK = threading.Lock()

DEFAULT_TMVIEW_SEARCH_URL = "https://www.tmdn.org/tmview/api/search/results?translate=true"
DEFAULT_TMVIEW_SOURCE_URL_BASE = "https://www.tmdn.org/tmdsview-cdc/trademark/data"
DEFAULT_IP_ECHO_URL = "https://api.ipify.org?format=json"
VALID_PROXY_SCHEMES = frozenset({"http", "https"})
VALID_ROTATION_STRATEGIES = frozenset({"round_robin", "random"})


def _parse_positive_int(raw_value: str | None, default: int, name: str) -> int:
    if raw_value is None or raw_value.strip() == "":
        return default
    try:
        parsed = int(raw_value.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a positive integer.") from exc
    if parsed <= 0:
        raise ConfigurationError(f"{name} must be a positive integer.")
    return parsed


def _parse_non_negative_int(raw_value: str | None, default: int, name: str) -> int:
    if raw_value is None or raw_value.strip() == "":
        return default
    try:
        parsed = int(raw_value.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a non-negative integer.") from exc
    if parsed < 0:
        raise ConfigurationError(f"{name} must be a non-negative integer.")
    return parsed


def _parse_positive_float(raw_value: str | None, default: float, name: str) -> float:
    if raw_value is None or raw_value.strip() == "":
        return default
    try:
        parsed = float(raw_value.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a positive number.") from exc
    if parsed <= 0:
        raise ConfigurationError(f"{name} must be greater than zero.")
    return parsed


def _parse_non_negative_float(raw_value: str | None, default: float, name: str) -> float:
    if raw_value is None or raw_value.strip() == "":
        return default
    try:
        parsed = float(raw_value.strip())
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a non-negative number.") from exc
    if parsed < 0:
        raise ConfigurationError(f"{name} must be non-negative.")
    return parsed


def validate_proxy_url(entry: str) -> str:
    """Validate an HTTP/HTTPS proxy URL and return it normalized."""
    cleaned = entry.strip()
    if not cleaned:
        raise ConfigurationError("Configured proxy URL must not be empty.")
    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise ConfigurationError("Configured proxy URL is malformed.") from exc
    if parsed.scheme.lower() not in VALID_PROXY_SCHEMES or not parsed.hostname:
        raise ConfigurationError("Configured proxy URL must use http:// or https:// with a host.")
    return cleaned


def _parse_proxy_urls(
    proxy_urls_raw: str | None, single_proxy_raw: str | None
) -> tuple[str, ...]:
    raw_entries: list[str] = []
    if proxy_urls_raw is not None and proxy_urls_raw.strip():
        raw_entries.extend(part.strip() for part in proxy_urls_raw.split(",") if part.strip())
    elif single_proxy_raw is not None and single_proxy_raw.strip():
        raw_entries.append(single_proxy_raw.strip())

    return tuple(validate_proxy_url(entry) for entry in raw_entries)


def _load_proxies_from_secrets_manager(secret_id: str) -> tuple[str, ...]:
    """Fetch and validate proxy URLs from AWS Secrets Manager without caching credentials in logs."""
    with _SECRET_CACHE_LOCK:
        cached = _SECRET_CACHE.get(secret_id)
        if cached is not None:
            return cached

    try:
        import boto3  # Available natively in the AWS Lambda Python runtime.
    except ImportError as exc:
        raise ConfigurationError(
            "PROXY_SECRET_ARN is set, but boto3 is unavailable in this environment."
        ) from exc

    try:
        try:
            from botocore.config import Config as BotoConfig

            sm_config = BotoConfig(
                connect_timeout=1.5,
                read_timeout=1.5,
                retries={"total_max_attempts": 1, "mode": "standard"},
            )
            client = boto3.client("secretsmanager", config=sm_config)
        except ImportError:
            client = boto3.client("secretsmanager")
        response = client.get_secret_value(SecretId=secret_id)
    except Exception as exc:
        raise ConfigurationError(
            f"Failed to retrieve proxy configuration from Secrets Manager ({type(exc).__name__})."
        ) from exc

    secret_string = response.get("SecretString")
    if not isinstance(secret_string, str) or not secret_string.strip():
        raise ConfigurationError("Secrets Manager proxy secret is empty.")

    stripped = secret_string.strip()
    if stripped.startswith("{"):
        try:
            parsed_json = json.loads(stripped)
        except ValueError as exc:
            raise ConfigurationError("Secrets Manager proxy secret contains invalid JSON.") from exc
        if not isinstance(parsed_json, dict):
            raise ConfigurationError("Secrets Manager proxy JSON must be an object.")
        proxies = _parse_proxy_urls(
            parsed_json.get("PROXY_URLS"),
            parsed_json.get("PROXY_URL"),
        )
    else:
        proxies = _parse_proxy_urls(stripped, None)

    if not proxies:
        raise ConfigurationError("Secrets Manager secret did not contain any proxy URLs.")
    with _SECRET_CACHE_LOCK:
        _SECRET_CACHE[secret_id] = proxies
    return proxies


def redact_proxy_url(proxy_url: str) -> str:
    """Return a proxy URL with embedded username/password redacted for safe logging."""
    try:
        parsed = urlsplit(proxy_url)
    except ValueError:
        return "<invalid-proxy-url>"
    if not parsed.username and not parsed.password:
        return proxy_url
    host_port = parsed.hostname or ""
    if parsed.port is not None:
        host_port = f"{host_port}:{parsed.port}"
    netloc = f"***:***@{host_port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


@dataclass(frozen=True)
class AppConfig:
    """Immutable application settings loaded from environment variables."""

    tmview_search_url: str = DEFAULT_TMVIEW_SEARCH_URL
    tmview_source_url_base: str = DEFAULT_TMVIEW_SOURCE_URL_BASE
    tmview_page_size: int = 30
    max_query_length: int = 200
    request_delay_seconds: float = 0.3
    connect_timeout: float = 3.0
    read_timeout: float = 7.0
    total_budget_seconds: float = 24.0
    max_retries: int = 1
    proxy_urls: tuple[str, ...] = field(default=(), repr=False)
    proxy_rotation_strategy: str = "round_robin"
    ip_echo_url: str = DEFAULT_IP_ECHO_URL
    log_level: str = "INFO"

    def __repr__(self) -> str:
        """Render config safely with any proxy credentials redacted."""
        redacted_proxies = tuple(redact_proxy_url(url) for url in self.proxy_urls)
        return (
            "AppConfig("
            f"tmview_search_url={self.tmview_search_url!r}, "
            f"tmview_source_url_base={self.tmview_source_url_base!r}, "
            f"tmview_page_size={self.tmview_page_size!r}, "
            f"max_query_length={self.max_query_length!r}, "
            f"request_delay_seconds={self.request_delay_seconds!r}, "
            f"connect_timeout={self.connect_timeout!r}, "
            f"read_timeout={self.read_timeout!r}, "
            f"total_budget_seconds={self.total_budget_seconds!r}, "
            f"max_retries={self.max_retries!r}, "
            f"proxy_urls={redacted_proxies!r}, "
            f"proxy_rotation_strategy={self.proxy_rotation_strategy!r}, "
            f"ip_echo_url={self.ip_echo_url!r}, "
            f"log_level={self.log_level!r})"
        )

    @classmethod
    def from_env(cls) -> AppConfig:
        """Build and validate AppConfig from process environment variables."""
        search_url = (os.getenv("TMVIEW_SEARCH_URL") or DEFAULT_TMVIEW_SEARCH_URL).strip()
        if not search_url.startswith("https://"):
            raise ConfigurationError("TMVIEW_SEARCH_URL must use HTTPS.")

        source_url_base = (
            os.getenv("TMVIEW_SOURCE_URL_BASE") or DEFAULT_TMVIEW_SOURCE_URL_BASE
        ).strip().rstrip("/")
        if not source_url_base.startswith("https://"):
            raise ConfigurationError("TMVIEW_SOURCE_URL_BASE must use HTTPS.")

        ip_echo_url = (os.getenv("IP_ECHO_URL") or DEFAULT_IP_ECHO_URL).strip()
        if not ip_echo_url.startswith("https://"):
            raise ConfigurationError("IP_ECHO_URL must use HTTPS.")

        rotation_strategy = (
            os.getenv("PROXY_ROTATION_STRATEGY") or "round_robin"
        ).strip().lower()
        if rotation_strategy not in VALID_ROTATION_STRATEGIES:
            raise ConfigurationError(
                "PROXY_ROTATION_STRATEGY must be 'round_robin' or 'random'."
            )

        proxy_urls = _parse_proxy_urls(os.getenv("PROXY_URLS"), os.getenv("PROXY_URL"))
        secret_arn = (os.getenv("PROXY_SECRET_ARN") or "").strip()
        if not proxy_urls and secret_arn:
            proxy_urls = _load_proxies_from_secrets_manager(secret_arn)

        return cls(
            tmview_search_url=search_url,
            tmview_source_url_base=source_url_base,
            tmview_page_size=_parse_positive_int(
                os.getenv("TMVIEW_PAGE_SIZE"), 30, "TMVIEW_PAGE_SIZE"
            ),
            max_query_length=_parse_positive_int(
                os.getenv("TMVIEW_MAX_QUERY_LENGTH"), 200, "TMVIEW_MAX_QUERY_LENGTH"
            ),
            request_delay_seconds=_parse_non_negative_float(
                os.getenv("TMVIEW_REQUEST_DELAY_SECONDS"),
                0.3,
                "TMVIEW_REQUEST_DELAY_SECONDS",
            ),
            connect_timeout=_parse_positive_float(
                os.getenv("HTTP_CONNECT_TIMEOUT"), 3.0, "HTTP_CONNECT_TIMEOUT"
            ),
            read_timeout=_parse_positive_float(
                os.getenv("HTTP_READ_TIMEOUT"), 7.0, "HTTP_READ_TIMEOUT"
            ),
            total_budget_seconds=_parse_positive_float(
                os.getenv("HTTP_TOTAL_BUDGET_SECONDS"), 24.0, "HTTP_TOTAL_BUDGET_SECONDS"
            ),
            max_retries=_parse_non_negative_int(
                os.getenv("HTTP_MAX_RETRIES"), 1, "HTTP_MAX_RETRIES"
            ),
            proxy_urls=proxy_urls,
            proxy_rotation_strategy=rotation_strategy,
            ip_echo_url=ip_echo_url,
            log_level=(os.getenv("LOG_LEVEL") or "INFO").strip().upper(),
        )
