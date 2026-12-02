"""Offline unit tests for TMview adapter, transformation, pagination, and HTTP client."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from src.adapters.tmview import (
    TMVIEW_SEARCH_FIELDS,
    TMviewAdapter,
    build_search_payload,
    build_source_url,
    format_applicant,
    parse_nice_classes,
    transform_search_response,
    validate_search_input,
)
from src.config import AppConfig, redact_proxy_url
from src.exceptions import (
    ConfigurationError,
    UpstreamAccessDeniedError,
    UpstreamConnectionError,
    UpstreamRateLimitError,
    UpstreamResponseError,
    UpstreamTimeoutError,
    ValidationError,
)
from src.services.http_client import HttpClient
from tests.fixtures.tmview_synthetic import (
    SYNTHETIC_TMVIEW_EMPTY_PAYLOAD,
    SYNTHETIC_TMVIEW_MISSING_OPTIONAL_PAYLOAD,
    SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD,
)


def _make_mock_response(
    *,
    status_code: int = 200,
    content_type: str = "application/json; charset=utf-8",
    json_data: Any = None,
    json_error: Exception | None = None,
    headers: dict[str, str] | None = None,
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    merged_headers = {"Content-Type": content_type}
    if headers:
        merged_headers.update(headers)
    resp.headers = merged_headers
    if json_error is not None:
        resp.json.side_effect = json_error
    else:
        resp.json.return_value = json_data
    return resp


def test_build_search_payload_page_1() -> None:
    payload = build_search_payload("nike", page=1, page_size=30)
    assert payload == {
        "page": "1",
        "pageSize": "30",
        "criteria": "C",
        "basicSearch": "nike",
        "newPage": True,
        "fields": list(TMVIEW_SEARCH_FIELDS),
    }


def test_build_search_payload_page_2_omits_new_page() -> None:
    payload = build_search_payload("nike", page=2, page_size=30)
    assert payload["page"] == "2"
    assert payload["pageSize"] == "30"
    assert payload["criteria"] == "C"
    assert payload["basicSearch"] == "nike"
    assert "newPage" not in payload
    assert payload["fields"] == list(TMVIEW_SEARCH_FIELDS)


@pytest.mark.parametrize("bad_query", [None, "", "   ", "\t\n"])
def test_validate_search_input_rejects_missing_or_blank_query(bad_query: str | None) -> None:
    with pytest.raises(ValidationError):
        validate_search_input(bad_query, 1)


def test_validate_search_input_defaults_page_to_1() -> None:
    assert validate_search_input("  nike  ", None) == ("nike", 1)
    assert validate_search_input("nike", "3") == ("nike", 3)


@pytest.mark.parametrize("bad_page", ["", "   ", 0, -1, "0", "-2", "abc", "1.5", True, False, 1.5])
def test_validate_search_input_rejects_invalid_page(bad_page: Any) -> None:
    with pytest.raises(ValidationError):
        validate_search_input("nike", bad_page)


def test_transform_search_response_maps_multiple_and_unicode_applicants_and_nice_classes() -> None:
    result = transform_search_response(
        SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD,
        query="synthmark",
        page=1,
        egress_ip="203.0.113.10",
    )
    serialized = result.to_dict()

    assert serialized["query"] == "synthmark"
    assert serialized["page"] == 1
    assert serialized["total_results"] == 2
    assert serialized["count"] == 2
    assert serialized["egress_ip"] == "203.0.113.10"

    parsed_ts = datetime.fromisoformat(serialized["fetched_live_at"])
    assert parsed_ts.tzinfo is not None

    first, second = serialized["results"]
    assert first == {
        "name": "SYNTHMARK ALPHA",
        "office": "EM",
        "status": "Registered",
        "application_number": "018000001",
        "nice_classes": [25, 35],
        "applicant": "Example Footwear Ltd; Example IP Holdings",
        "application_date": "2024-01-15T00:00:00.000Z",
        "st13": "SYNTH000000000001",
        "source_url": "https://www.tmdn.org/tmdsview-cdc/trademark/data/SYNTH000000000001",
    }
    assert second["nice_classes"] == [9, 42]
    assert second["applicant"] == "Société Générale Exemple; 株式会社テスト"
    assert second["source_url"] == (
        "https://www.tmdn.org/tmdsview-cdc/trademark/data/SYNTH000000000002"
    )


def test_transform_search_response_handles_empty_results() -> None:
    result = transform_search_response(
        SYNTHETIC_TMVIEW_EMPTY_PAYLOAD,
        query="nonexistentbrand",
        page=1,
        egress_ip="203.0.113.10",
    )
    assert result.total_results == 0
    assert result.count == 0
    assert result.results == []


def test_transform_search_response_preserves_missing_optional_fields() -> None:
    result = transform_search_response(
        SYNTHETIC_TMVIEW_MISSING_OPTIONAL_PAYLOAD,
        query="partial",
        page=1,
        egress_ip="203.0.113.10",
    )
    assert result.count == 1
    record = result.results[0]
    assert record.name == "PARTIAL RECORD"
    assert record.application_number is None
    assert record.nice_classes == []
    assert record.applicant is None
    assert record.application_date is None
    assert record.st13 is None
    assert record.source_url is None


@pytest.mark.parametrize(
    "bad_payload",
    [
        [],
        "not-a-dict",
        {"tradeMarks": []},  # missing totalResults
        {"totalResults": "10", "tradeMarks": []},  # wrong type
        {"totalResults": True, "tradeMarks": []},  # bool is not valid int
        {"totalResults": -1, "tradeMarks": []},  # negative total
        {"totalResults": 1},  # missing tradeMarks
        {"totalResults": 1, "tradeMarks": "not-a-list"},
        {"totalResults": 1, "tradeMarks": ["bad-item"]},
    ],
)
def test_transform_search_response_rejects_malformed_top_level_data(bad_payload: Any) -> None:
    with pytest.raises(UpstreamResponseError):
        transform_search_response(bad_payload, query="nike", page=1)


def test_field_helpers_reject_malformed_types() -> None:
    with pytest.raises(UpstreamResponseError):
        parse_nice_classes("25")
    with pytest.raises(UpstreamResponseError):
        parse_nice_classes([True])
    with pytest.raises(UpstreamResponseError):
        format_applicant({"name": "bad"})
    with pytest.raises(UpstreamResponseError):
        build_source_url(12345)


def test_adapter_sends_exact_paginated_request_through_mocked_session() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _make_mock_response(
        json_data=SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD
    )
    client = HttpClient(
        connect_timeout=3.0,
        read_timeout=10.0,
        max_retries=0,
        request_delay_seconds=0.0,
        session=session,
    )
    adapter = TMviewAdapter(config=AppConfig(), http_client=client)

    response = adapter.search(
        "nike",
        page=2,
        proxy_url="http://proxyuser:secret@proxy.example.com:8080",
        egress_ip="198.51.100.42",
    )

    assert response.page == 2
    assert response.count == 2
    assert response.egress_ip == "198.51.100.42"
    session.request.assert_called_once()
    call_kwargs = session.request.call_args.kwargs
    assert call_kwargs["method"] == "POST"
    assert call_kwargs["url"] == "https://www.tmdn.org/tmview/api/search/results?translate=true"
    assert call_kwargs["verify"] is True
    assert call_kwargs["timeout"] == (3.0, 10.0)
    assert call_kwargs["proxies"] == {
        "http": "http://proxyuser:secret@proxy.example.com:8080",
        "https": "http://proxyuser:secret@proxy.example.com:8080",
    }
    assert call_kwargs["json"]["page"] == "2"
    assert "newPage" not in call_kwargs["json"]


def test_http_client_requires_proxy_and_never_falls_back_to_direct() -> None:
    session = MagicMock(spec=requests.Session)
    client = HttpClient(session=session)
    with pytest.raises(ConfigurationError):
        client.request_json("POST", "https://www.tmdn.org/tmview/api/search/results", proxy_url=None)
    session.request.assert_not_called()


def test_http_client_handles_timeout_and_connection_error() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.side_effect = requests.exceptions.Timeout("read timed out")
    client = HttpClient(max_retries=1, request_delay_seconds=0.0, session=session, sleep_fn=lambda _: None)

    with pytest.raises(UpstreamTimeoutError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )
    assert session.request.call_count == 2

    session.reset_mock()
    session.request.side_effect = requests.exceptions.ProxyError("proxy unreachable")
    with pytest.raises(UpstreamConnectionError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )


def test_http_client_handles_403_without_retrying() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _make_mock_response(status_code=403)
    client = HttpClient(max_retries=2, request_delay_seconds=0.0, session=session)

    with pytest.raises(UpstreamAccessDeniedError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )
    assert session.request.call_count == 1


def test_http_client_handles_429_with_retry_after_without_hammering() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _make_mock_response(
        status_code=429,
        headers={"Retry-After": "12"},
    )
    client = HttpClient(max_retries=2, request_delay_seconds=0.0, session=session)

    with pytest.raises(UpstreamRateLimitError) as exc_info:
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )
    assert exc_info.value.retry_after == 12
    assert session.request.call_count == 1


def test_http_client_handles_5xx_and_invalid_json_or_content_type() -> None:
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _make_mock_response(status_code=503)
    client = HttpClient(max_retries=1, request_delay_seconds=0.0, session=session, sleep_fn=lambda _: None)

    with pytest.raises(UpstreamResponseError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )
    assert session.request.call_count == 2

    session.reset_mock()
    session.request.return_value = _make_mock_response(
        status_code=200,
        content_type="text/html",
        json_data={},
    )
    with pytest.raises(UpstreamResponseError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )

    session.reset_mock()
    session.request.return_value = _make_mock_response(
        status_code=200,
        content_type="application/json",
        json_error=ValueError("Expecting value"),
    )
    with pytest.raises(UpstreamResponseError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url="http://proxy.example.com:8080",
        )


def test_proxy_credentials_are_redacted_in_helpers_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    secret_url = "http://myuser:mysupersecret@proxy.example.com:8080"
    assert "myuser" not in redact_proxy_url(secret_url)
    assert "mysupersecret" not in redact_proxy_url(secret_url)
    assert redact_proxy_url(secret_url) == "http://***:***@proxy.example.com:8080"

    session = MagicMock(spec=requests.Session)
    session.request.return_value = _make_mock_response(status_code=403)
    client = HttpClient(max_retries=0, request_delay_seconds=0.0, session=session)

    with caplog.at_level(logging.WARNING), pytest.raises(UpstreamAccessDeniedError):
        client.request_json(
            "POST",
            "https://www.tmdn.org/tmview/api/search/results",
            proxy_url=secret_url,
        )

    assert "mysupersecret" not in caplog.text
    assert "myuser" not in caplog.text
