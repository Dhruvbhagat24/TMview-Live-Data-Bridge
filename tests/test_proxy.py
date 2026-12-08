"""Offline tests for ProxyManager, credential redaction, and transport isolation."""

from __future__ import annotations

import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

from src.adapters.tmview import TMviewAdapter
from src.config import AppConfig, redact_proxy_url
from src.exceptions import (
    ConfigurationError,
    UpstreamAccessDeniedError,
    UpstreamRateLimitError,
    UpstreamResponseError,
    UpstreamTimeoutError,
)
from src.handler import handle_request
from src.services.http_client import HttpClient
from src.services.proxy import ProxyManager


def _mock_response(
    status_code: int,
    *,
    content_type: str = "application/json",
    json_data: object = None,
    headers: dict[str, str] | None = None,
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    merged_headers = {"Content-Type": content_type}
    if headers:
        merged_headers.update(headers)
    resp.headers = merged_headers
    resp.json.return_value = json_data
    return resp


def test_proxy_manager_rejects_missing_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_URL", raising=False)
    monkeypatch.delenv("PROXY_URLS", raising=False)
    config = AppConfig.from_env()
    with pytest.raises(ConfigurationError):
        ProxyManager.from_config(config)


@pytest.mark.parametrize(
    "bad_proxy",
    [
        "ftp://proxy.example.com:21",
        "not-a-proxy-url",
        "http://",
        "socks5://proxy.example.com:1080",
    ],
)
def test_app_config_rejects_invalid_proxy_urls(
    monkeypatch: pytest.MonkeyPatch, bad_proxy: str
) -> None:
    monkeypatch.setenv("PROXY_URL", bad_proxy)
    monkeypatch.delenv("PROXY_URLS", raising=False)
    with pytest.raises(ConfigurationError):
        AppConfig.from_env()


def test_single_and_multiple_proxy_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URL", "http://u1:p1@proxy1.example.com:8080")
    monkeypatch.delenv("PROXY_URLS", raising=False)
    single_cfg = AppConfig.from_env()
    assert single_cfg.proxy_urls == ("http://u1:p1@proxy1.example.com:8080",)

    monkeypatch.setenv(
        "PROXY_URLS",
        "http://u1:p1@proxy1.example.com:8080, https://u2:p2@proxy2.example.com:8443",
    )
    multi_cfg = AppConfig.from_env()
    assert multi_cfg.proxy_urls == (
        "http://u1:p1@proxy1.example.com:8080",
        "https://u2:p2@proxy2.example.com:8443",
    )


def test_proxy_manager_round_robin_and_session_template_rotation() -> None:
    manager = ProxyManager(
        [
            "http://u1:p1@proxy1.example.com:8080",
            "http://u2-session-{session}:p2@proxy2.example.com:8080",
        ],
        strategy="round_robin",
        session_id_factory=lambda: "sess123",
    )
    assert manager.route_count == 2

    first = manager.select_route()
    second = manager.select_route()
    third = manager.select_route()

    assert first.route_index == 0
    assert first.url == "http://u1:p1@proxy1.example.com:8080"
    assert first.session_id is None

    assert second.route_index == 1
    assert second.session_id == "sess123"
    assert second.url == "http://u2-session-sess123:p2@proxy2.example.com:8080"

    assert third.route_index == 0


def test_proxy_manager_random_selection_stays_within_configured_routes() -> None:
    urls = (
        "http://u1:p1@proxy1.example.com:8080",
        "http://u2:p2@proxy2.example.com:8080",
    )
    manager = ProxyManager(urls, strategy="random")
    chosen = {manager.select_route().url for _ in range(10)}
    assert chosen.issubset(set(urls))


def test_credentials_are_redacted_in_config_and_route_repr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_proxy = "http://secretuser:topsecretpass@proxy.example.com:8080"
    monkeypatch.setenv("PROXY_URLS", secret_proxy)
    config = AppConfig.from_env()
    route = ProxyManager.from_config(config).select_route()

    assert "secretuser" not in repr(config)
    assert "topsecretpass" not in repr(config)
    assert "secretuser" not in repr(route)
    assert "topsecretpass" not in repr(route)
    assert redact_proxy_url(secret_proxy) == "http://***:***@proxy.example.com:8080"


def test_http_client_ignores_environment_proxy_overrides_and_disables_direct_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://rogue-env-proxy:9999")
    monkeypatch.setenv("HTTPS_PROXY", "http://rogue-env-proxy:9999")

    real_session = requests.Session()
    client = HttpClient(session=real_session)
    assert real_session.trust_env is False

    with pytest.raises(ConfigurationError):
        client.request_json(
            "GET",
            "https://api.ipify.org?format=json",
            proxy_url=None,
            require_proxy=True,
        )


def test_http_client_rejects_unverified_redirects() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(
        302,
        headers={"Location": "http://unverified.example.com/"},
    )
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    with pytest.raises(UpstreamResponseError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )
    assert session.request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    ("status_code", "expected_exc", "expected_http"),
    [
        (403, UpstreamAccessDeniedError, 502),
        (429, UpstreamRateLimitError, 429),
    ],
)
def test_handler_does_not_rotate_proxy_on_403_or_429(
    status_code: int,
    expected_exc: type[Exception],
    expected_http: int,
) -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(
        status_code,
        headers={"Retry-After": "15"} if status_code == 429 else None,
    )
    config = AppConfig(
        proxy_urls=(
            "http://u1:p1@proxy1.example.com:8080",
            "http://u2:p2@proxy2.example.com:8080",
        )
    )
    proxy_manager = MagicMock(wraps=ProxyManager.from_config(config))
    client = HttpClient(max_retries=1, request_delay_seconds=0.0, session=session)
    adapter = TMviewAdapter(config=config, http_client=client)

    event = {
        "requestContext": {"http": {"method": "GET"}, "requestId": "req-no-rotate"},
        "rawPath": "/search",
        "queryStringParameters": {"q": "nike"},
    }
    response = handle_request(
        event,
        config=config,
        proxy_manager=proxy_manager,
        http_client=client,
        adapter=adapter,
    )

    assert response["statusCode"] == expected_http
    assert proxy_manager.select_route.call_count == 1
    assert session.request.call_count == 1
    assert expected_exc is not None


def test_app_config_loads_proxies_from_secrets_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_URL", raising=False)
    monkeypatch.delenv("PROXY_URLS", raising=False)
    secret_arn = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:claw-tmview/proxies-AbCdEf"
    monkeypatch.setenv("PROXY_SECRET_ARN", secret_arn)

    mock_sm_client = MagicMock()
    mock_sm_client.get_secret_value.return_value = {
        "SecretString": json.dumps(
            {
                "PROXY_URLS": (
                    "http://smuser:smpass@proxy1.example.com:8080,"
                    "http://smuser:smpass@proxy2.example.com:8080"
                )
            }
        )
    }
    fake_boto3 = SimpleNamespace(client=lambda service: mock_sm_client)
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)

    config = AppConfig.from_env()
    assert len(config.proxy_urls) == 2
    assert "smuser" not in repr(config)
    assert "smpass" not in repr(config)
    mock_sm_client.get_secret_value.assert_called_once_with(SecretId=secret_arn)


def test_http_client_deadline_aware_aborts_retry_when_budget_low() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.side_effect = requests.exceptions.Timeout("slow upstream")
    client = HttpClient(
        connect_timeout=2.0,
        read_timeout=4.5,
        max_retries=2,
        request_delay_seconds=0.5,
        session=session,
        sleep_fn=lambda _: None,
    )
    # Only 1.2s remaining: enough for 1 clamped attempt, not enough for retry delay + attempt.
    with pytest.raises(UpstreamTimeoutError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
            deadline_monotonic=time.monotonic() + 1.2,
        )
    assert session.request.call_count == 1
    sent_timeout = session.request.call_args.kwargs["timeout"]
    assert sent_timeout[0] <= 2.0 and sent_timeout[1] <= 4.5
