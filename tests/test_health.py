"""Offline tests for egress IP verification and the GET /health endpoint."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from src.config import AppConfig
from src.exceptions import (
    UpstreamConnectionError,
    UpstreamResponseError,
    UpstreamTimeoutError,
)
from src.handler import handle_request
from src.services.http_client import HttpClient
from src.services.proxy import ProxyManager, ProxyRoute, fetch_egress_ip
from tests.fixtures.tmview_synthetic import SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD


def _mock_response(
    *,
    status_code: int = 200,
    content_type: str = "application/json",
    json_data: Any = None,
    json_error: Exception | None = None,
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.headers = {"Content-Type": content_type}
    if json_error is not None:
        resp.json.side_effect = json_error
    else:
        resp.json.return_value = json_data
    return resp


def test_fetch_egress_ip_accepts_ipv4_and_ipv6() -> None:
    route = ProxyRoute(url="http://user:pass@proxy.example.com:8080", route_index=0)
    session = MagicMock(spec=requests.Session)
    session.request.side_effect = [
        _mock_response(json_data={"ip": "203.0.113.45"}),
        _mock_response(json_data={"ip": "2001:0db8:0000:0000:0000:0000:0000:0001"}),
    ]
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    assert fetch_egress_ip(client, "https://api.ipify.org?format=json", route) == "203.0.113.45"
    assert fetch_egress_ip(client, "https://api.ipify.org?format=json", route) == "2001:db8::1"


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"ip": ""},
        {"ip": None},
        {"ip": 12345},
        {"ip": "not-an-ip"},
        {"ip": "999.999.999.999"},
        {"ip": "203.0.113.1, 203.0.113.2"},
    ],
)
def test_fetch_egress_ip_rejects_missing_or_invalid_ips(bad_payload: dict[str, Any]) -> None:
    route = ProxyRoute(url="http://proxy.example.com:8080", route_index=0)
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(json_data=bad_payload)
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    with pytest.raises(UpstreamResponseError):
        fetch_egress_ip(client, "https://api.ipify.org?format=json", route)


def test_fetch_egress_ip_handles_malformed_json_timeout_and_proxy_failure() -> None:
    route = ProxyRoute(url="http://proxy.example.com:8080", route_index=0)
    session = MagicMock(spec=requests.Session)
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    session.request.return_value = _mock_response(json_error=ValueError("invalid json"))
    with pytest.raises(UpstreamResponseError):
        fetch_egress_ip(client, "https://api.ipify.org?format=json", route)

    session.request.side_effect = requests.exceptions.Timeout("echo timed out")
    with pytest.raises(UpstreamTimeoutError):
        fetch_egress_ip(client, "https://api.ipify.org?format=json", route)

    session.request.side_effect = requests.exceptions.ProxyError("proxy down")
    with pytest.raises(UpstreamConnectionError):
        fetch_egress_ip(client, "https://api.ipify.org?format=json", route)


def test_health_endpoint_returns_exact_schema_and_failure_status() -> None:
    config = AppConfig(proxy_urls=("http://u:p@proxy1.example.com:8080",))
    proxy_manager = ProxyManager.from_config(config)

    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(json_data={"ip": "198.51.100.88"})
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    event = {
        "requestContext": {"http": {"method": "GET"}, "requestId": "health-1"},
        "rawPath": "/health",
    }
    ok_resp = handle_request(
        event,
        config=config,
        proxy_manager=proxy_manager,
        http_client=client,
    )
    assert ok_resp["statusCode"] == 200
    assert json.loads(ok_resp["body"]) == {
        "status": "ok",
        "egress_ip": "198.51.100.88",
    }

    session.request.side_effect = requests.exceptions.ProxyError("proxy refused")
    fail_resp = handle_request(
        event,
        config=config,
        proxy_manager=proxy_manager,
        http_client=client,
    )
    assert fail_resp["statusCode"] == 503
    fail_body = json.loads(fail_resp["body"])
    assert fail_body["error"]["code"] == "upstream_connection_error"


def test_search_reuses_exact_same_selected_proxy_route_for_tmview_and_ip_echo() -> None:
    config = AppConfig(
        proxy_urls=(
            "http://u1:p1@proxy1.example.com:8080",
            "http://u2:p2@proxy2.example.com:8080",
        )
    )
    proxy_manager = ProxyManager.from_config(config)

    session = MagicMock(spec=requests.Session)
    session.request.side_effect = [
        _mock_response(json_data=SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD),
        _mock_response(json_data={"ip": "198.51.100.99"}),
    ]
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    event = {
        "requestContext": {"http": {"method": "GET"}, "requestId": "paired-1"},
        "rawPath": "/search",
        "queryStringParameters": {"q": "synthmark"},
    }
    response = handle_request(
        event,
        config=config,
        proxy_manager=proxy_manager,
        http_client=client,
    )
    assert response["statusCode"] == 200
    assert session.request.call_count == 2
    tmview_proxies = session.request.call_args_list[0].kwargs["proxies"]
    echo_proxies = session.request.call_args_list[1].kwargs["proxies"]
    assert tmview_proxies == echo_proxies == {
        "http": "http://u1:p1@proxy1.example.com:8080",
        "https": "http://u1:p1@proxy1.example.com:8080",
    }
