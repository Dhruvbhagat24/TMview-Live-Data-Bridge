"""Offline tests for FastAPI Render wrapper, /livez, rate limiting, and concurrency."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
from fastapi.testclient import TestClient

import src.app as app_module
from src.app import SlidingWindowRateLimiter, app
from tests.fixtures.tmview_synthetic import SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    app_module._SEARCH_RATE_LIMITER.reset()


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


def test_fastapi_livez_requires_no_proxy_or_external_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_URL", raising=False)
    monkeypatch.delenv("PROXY_URLS", raising=False)
    mock_session = MagicMock(spec=requests.Session)
    monkeypatch.setattr("src.services.http_client.requests.Session", lambda: mock_session)

    client = TestClient(app)
    response = client.get("/livez")

    assert response.status_code == 200
    assert response.json() == {"status": "live"}
    assert response.headers["cache-control"] == "no-store"
    mock_session.request.assert_not_called()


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


def test_fastapi_rate_limit_forwards_upstream_retry_after(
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


def test_fastapi_search_enforces_local_sliding_window_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_URLS", "http://u:p@proxy1.example.com:8080")
    monkeypatch.setattr(
        app_module,
        "_SEARCH_RATE_LIMITER",
        SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0),
    )

    real_session_cls = requests.Session

    def _new_session() -> MagicMock:
        sess = MagicMock(spec=real_session_cls)
        sess.request.side_effect = [
            _mock_response(json_data=SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD),
            _mock_response(json_data={"ip": "203.0.113.10"}),
        ]
        return sess

    monkeypatch.setattr("src.services.http_client.requests.Session", _new_session)
    monkeypatch.setattr("src.services.http_client.time.sleep", lambda _: None)

    client = TestClient(app)
    assert client.get("/search", params={"q": "nike"}).status_code == 200
    assert client.get("/search", params={"q": "nike"}).status_code == 200

    blocked = client.get("/search", params={"q": "nike"})
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert blocked.json()["error"]["code"] == "rate_limit_exceeded"


def test_concurrent_fastapi_requests_rotate_thread_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "PROXY_URLS",
        "http://u1:p1@198.51.100.1:8000,http://u2:p2@198.51.100.2:8000",
    )
    monkeypatch.setenv("PROXY_ROTATION_STRATEGY", "round_robin")

    real_session_cls = requests.Session

    def _new_session() -> MagicMock:
        sess = MagicMock(spec=real_session_cls)

        def _request(**kwargs: Any) -> MagicMock:
            proxy_str = kwargs["proxies"]["http"]
            ip = "198.51.100.1" if "198.51.100.1" in proxy_str else "198.51.100.2"
            return _mock_response(json_data={"ip": ip})

        sess.request.side_effect = _request
        return sess

    monkeypatch.setattr("src.services.http_client.requests.Session", _new_session)
    client = TestClient(app)

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.get("/health"), range(8)))

    assert all(resp.status_code == 200 for resp in responses)
    ips = [resp.json()["egress_ip"] for resp in responses]
    assert ips.count("198.51.100.1") == 4
    assert ips.count("198.51.100.2") == 4
