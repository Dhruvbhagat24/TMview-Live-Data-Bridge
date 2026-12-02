"""Offline tests for AWS Lambda API Gateway HTTP API v2.0 handler."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from src.exceptions import UnverifiedIntegrationError
from src.handler import lambda_handler
from tests.fixtures.tmview_synthetic import SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD


def _api_event(
    *,
    method: str = "GET",
    path: str = "/search",
    query_params: dict[str, str] | None = None,
    request_id: str = "req-123",
    stage: str = "$default",
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "version": "2.0",
        "rawPath": path,
        "requestContext": {
            "requestId": request_id,
            "stage": stage,
            "http": {"method": method, "path": path},
        },
    }
    if query_params is not None:
        event["queryStringParameters"] = query_params
    return event


def _mock_response(
    *,
    status_code: int = 200,
    content_type: str = "application/json",
    json_data: Any = None,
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


def test_lambda_handler_search_exact_schema_default_page_and_unicode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URL", "http://u:p@proxy.example.com:8080")
    monkeypatch.delenv("PROXY_URLS", raising=False)

    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.side_effect = [
        _mock_response(json_data=SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD),
        _mock_response(json_data={"ip": "203.0.113.7"}),
    ]
    monkeypatch.setattr(
        "src.services.http_client.requests.Session",
        lambda: mock_session,
    )
    monkeypatch.setattr("src.services.http_client.time.sleep", lambda _: None)

    resp = lambda_handler(_api_event(query_params={"q": "café"}))
    assert resp["statusCode"] == 200
    assert resp["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert '"Société Générale Exemple; 株式会社テスト"' in resp["body"]

    body = json.loads(resp["body"])
    assert set(body.keys()) == {
        "query",
        "page",
        "total_results",
        "count",
        "results",
        "egress_ip",
        "fetched_live_at",
    }
    assert body["query"] == "café"
    assert body["page"] == 1
    assert body["total_results"] == 2
    assert body["count"] == 2
    assert body["egress_ip"] == "203.0.113.7"
    assert datetime.fromisoformat(body["fetched_live_at"]).tzinfo is not None

    for item in body["results"]:
        assert set(item.keys()) == {
            "name",
            "office",
            "status",
            "application_number",
            "nice_classes",
            "applicant",
            "application_date",
            "st13",
            "source_url",
        }

    sent_payload = mock_session.request.call_args_list[0].kwargs["json"]
    assert sent_payload["page"] == "1"
    assert sent_payload["newPage"] is True


def test_lambda_handler_search_page_2_and_stage_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URL", "http://u:p@proxy.example.com:8080")
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.side_effect = [
        _mock_response(json_data=SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD),
        _mock_response(json_data={"ip": "203.0.113.8"}),
    ]
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)
    monkeypatch.setattr("src.services.http_client.time.sleep", lambda _: None)

    resp = lambda_handler(
        _api_event(
            path="/prod/search",
            stage="prod",
            query_params={"q": "nike", "page": "2"},
        )
    )
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])
    assert body["page"] == 2
    sent_payload = mock_session.request.call_args_list[0].kwargs["json"]
    assert sent_payload["page"] == "2"
    assert "newPage" not in sent_payload


@pytest.mark.parametrize(
    "query_params",
    [
        None,
        {},
        {"q": ""},
        {"q": "   "},
        {"q": "nike", "page": ""},
        {"q": "nike", "page": "   "},
        {"q": "nike", "page": "0"},
        {"q": "nike", "page": "-1"},
        {"q": "nike", "page": "abc"},
        {"q": "nike", "page": "1.5"},
    ],
)
def test_lambda_handler_invalid_search_inputs_return_400(
    monkeypatch: pytest.MonkeyPatch, query_params: dict[str, str] | None
) -> None:
    monkeypatch.setenv("PROXY_URL", "http://u:p@proxy.example.com:8080")
    resp = lambda_handler(_api_event(query_params=query_params))
    assert resp["statusCode"] == 400
    body = json.loads(resp["body"])
    assert body["error"]["code"] == "invalid_request"


def test_lambda_handler_unknown_route_404_and_unsupported_method_405() -> None:
    not_found = lambda_handler(_api_event(path="/nonexistent"))
    assert not_found["statusCode"] == 404
    assert json.loads(not_found["body"])["error"]["code"] == "not_found"

    for route in ("/search", "/health"):
        method_err = lambda_handler(_api_event(method="POST", path=route))
        assert method_err["statusCode"] == 405
        assert method_err["headers"]["Allow"] == "GET"
        assert json.loads(method_err["body"])["error"]["code"] == "method_not_allowed"


def test_lambda_handler_health_success_and_missing_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_URL", raising=False)
    monkeypatch.delenv("PROXY_URLS", raising=False)

    missing_health = lambda_handler(_api_event(path="/health"))
    assert missing_health["statusCode"] == 503
    assert json.loads(missing_health["body"])["error"]["code"] == "configuration_error"

    missing_search = lambda_handler(
        _api_event(path="/search", query_params={"q": "nike"})
    )
    assert missing_search["statusCode"] == 503

    monkeypatch.setenv("PROXY_URL", "http://u:p@proxy.example.com:8080")
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.return_value = _mock_response(json_data={"ip": "198.51.100.12"})
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)

    ok_health = lambda_handler(_api_event(path="/health"))
    assert ok_health["statusCode"] == 200
    assert json.loads(ok_health["body"]) == {"status": "ok", "egress_ip": "198.51.100.12"}


@pytest.mark.parametrize(
    ("side_effect", "expected_status", "expected_code", "expected_headers"),
    [
        (
            _mock_response(status_code=403),
            502,
            "upstream_access_denied",
            {},
        ),
        (
            _mock_response(status_code=429, headers={"Retry-After": "30"}),
            429,
            "upstream_rate_limited",
            {"Retry-After": "30"},
        ),
        (
            requests.exceptions.Timeout("timed out"),
            504,
            "upstream_timeout",
            {},
        ),
        (
            _mock_response(status_code=200, json_data={"unexpected": []}),
            502,
            "upstream_bad_response",
            {},
        ),
    ],
)
def test_lambda_handler_upstream_failures(
    monkeypatch: pytest.MonkeyPatch,
    side_effect: Any,
    expected_status: int,
    expected_code: str,
    expected_headers: dict[str, str],
) -> None:
    monkeypatch.setenv("PROXY_URL", "http://u:p@proxy.example.com:8080")
    monkeypatch.setenv("HTTP_MAX_RETRIES", "0")
    mock_session = MagicMock(spec=requests.Session)
    if isinstance(side_effect, Exception):
        mock_session.request.side_effect = side_effect
    else:
        mock_session.request.return_value = side_effect
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)

    resp = lambda_handler(_api_event(query_params={"q": "nike"}))
    assert resp["statusCode"] == expected_status
    body = json.loads(resp["body"])
    assert body["error"]["code"] == expected_code
    for key, val in expected_headers.items():
        assert resp["headers"][key] == val


def test_lambda_handler_unexpected_exception_sanitised_and_secrets_redacted(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_user = "supersecretuser"
    secret_pass = "supersecretpassword123"
    monkeypatch.setenv("PROXY_URL", f"http://{secret_user}:{secret_pass}@proxy.example.com:8080")

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"boom with {secret_pass}")

    monkeypatch.setattr("src.handler.TMviewAdapter.search", explode)

    with caplog.at_level(logging.INFO):
        resp = lambda_handler(_api_event(query_params={"q": "confidentialbrand"}))

    assert resp["statusCode"] == 500
    assert secret_pass not in resp["body"]
    assert secret_user not in resp["body"]
    assert "RuntimeError" not in resp["body"]
    assert json.loads(resp["body"]) == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected internal error occurred.",
        }
    }

    assert secret_pass not in caplog.text
    assert secret_user not in caplog.text
    assert "confidentialbrand" not in caplog.text


def test_lambda_handler_returns_501_for_unverified_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URL", "http://u:p@proxy.example.com:8080")

    def raise_unverified(*args: Any, **kwargs: Any) -> Any:
        raise UnverifiedIntegrationError("Pending live capture verification.")

    monkeypatch.setattr("src.handler.TMviewAdapter.search", raise_unverified)
    resp = lambda_handler(_api_event(query_params={"q": "nike"}))
    assert resp["statusCode"] == 501
    assert json.loads(resp["body"])["error"]["code"] == "not_implemented"
