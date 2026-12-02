"""Offline tests for the FastAPI Render wrapper verifying parity with Lambda handler."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
from fastapi.testclient import TestClient

from src.app import app
from tests.fixtures.tmview_synthetic import SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD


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


def test_fastapi_health_endpoint_matches_assignment_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URLS", "http://u:p@proxy1.example.com:8080")
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.return_value = _mock_response(json_data={"ip": "198.51.100.77"})
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)

    client = TestClient(app)
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "egress_ip": "198.51.100.77"}
    assert response.headers["cache-control"] == "no-store"


def test_fastapi_search_endpoint_preserves_schema_pagination_and_unicode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URLS", "http://u:p@proxy1.example.com:8080")
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.side_effect = [
        _mock_response(json_data=SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD),
        _mock_response(json_data={"ip": "203.0.113.55"}),
    ]
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)
    monkeypatch.setattr("src.services.http_client.time.sleep", lambda _: None)

    client = TestClient(app)
    response = client.get("/search", params={"q": "nike", "page": "2"})

    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "nike"
    assert body["page"] == 2
    assert body["total_results"] == 2
    assert body["count"] == 2
    assert body["egress_ip"] == "203.0.113.55"
    assert body["results"][1]["applicant"] == "Société Générale Exemple; 株式会社テスト"
    sent_payload = mock_session.request.call_args_list[0].kwargs["json"]
    assert sent_payload["page"] == "2"
    assert "newPage" not in sent_payload


def test_fastapi_validation_routing_and_error_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URLS", "http://u:p@proxy1.example.com:8080")
    client = TestClient(app)

    empty_q = client.get("/search", params={"q": "  "})
    assert empty_q.status_code == 400
    assert empty_q.json()["error"]["code"] == "invalid_request"

    empty_page = client.get("/search?q=nike&page=")
    assert empty_page.status_code == 400
    assert empty_page.json()["error"]["code"] == "invalid_request"

    not_found = client.get("/unknown")
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "not_found"

    method_err = client.post("/search")
    assert method_err.status_code == 405
    assert method_err.headers["allow"] == "GET"
    assert json.loads(method_err.text)["error"]["code"] == "method_not_allowed"


def test_fastapi_rate_limit_forwards_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URLS", "http://u:p@proxy1.example.com:8080")
    monkeypatch.setenv("HTTP_MAX_RETRIES", "0")
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.return_value = _mock_response(
        status_code=429,
        headers={"Retry-After": "25"},
    )
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)

    client = TestClient(app)
    response = client.get("/search", params={"q": "nike"})

    assert response.status_code == 429
    assert response.headers["retry-after"] == "25"
    assert response.json()["error"]["code"] == "upstream_rate_limited"
