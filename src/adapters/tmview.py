"""TMview public trademark search adapter and pure transformation functions."""

from __future__ import annotations

from typing import Any

from src.adapters.base import TrademarkSearchAdapter
from src.config import DEFAULT_TMVIEW_SOURCE_URL_BASE, AppConfig
from src.exceptions import UpstreamResponseError, ValidationError
from src.schemas import SearchResponse, TrademarkRecord, utc_timestamp_iso
from src.services.http_client import HttpClient

TMVIEW_SEARCH_FIELDS: tuple[str, ...] = (
    "ST13",
    "markImageURI",
    "tmName",
    "tmOffice",
    "applicationNumber",
    "applicationDate",
    "tradeMarkStatus",
    "niceClass",
    "applicantName",
)

TMVIEW_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def validate_search_input(
    query: str | None,
    page: int | str | None = 1,
    *,
    max_query_length: int = 200,
) -> tuple[str, int]:
    """Validate search query and 1-based page number."""
    if query is None or not isinstance(query, str):
        raise ValidationError("Query parameter 'q' is required.")
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValidationError("Query parameter 'q' must not be empty.")
    if len(cleaned_query) > max_query_length:
        raise ValidationError(
            f"Query parameter 'q' must not exceed {max_query_length} characters."
        )

    if page is None:
        return cleaned_query, 1

    if isinstance(page, bool):
        raise ValidationError("Query parameter 'page' must be a positive integer.")

    if isinstance(page, int):
        parsed_page = page
    elif isinstance(page, str):
        stripped = page.strip()
        if not stripped or not stripped.isdigit():
            raise ValidationError("Query parameter 'page' must be a positive integer.")
        parsed_page = int(stripped)
    else:
        raise ValidationError("Query parameter 'page' must be a positive integer.")

    if parsed_page < 1:
        raise ValidationError("Query parameter 'page' must be at least 1.")

    return cleaned_query, parsed_page


def build_search_payload(query: str, page: int, page_size: int = 30) -> dict[str, Any]:
    """Build the verified TMview POST JSON payload for a given query and 1-based page."""
    payload: dict[str, Any] = {
        "page": str(page),
        "pageSize": str(page_size),
        "criteria": "C",
        "basicSearch": query,
        "fields": list(TMVIEW_SEARCH_FIELDS),
    }
    if page == 1:
        payload["newPage"] = True
    return payload


def build_search_headers() -> dict[str, str]:
    """Build public JSON request headers without cookies or hardcoded tokens."""
    return {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": "https://www.tmdn.org",
        "Referer": "https://www.tmdn.org/tmview/",
        "User-Agent": TMVIEW_BROWSER_USER_AGENT,
    }


def build_source_url(
    st13: Any, source_url_base: str = DEFAULT_TMVIEW_SOURCE_URL_BASE
) -> str | None:
    """Construct the canonical TMview trademark record URL from an ST13 identifier."""
    if st13 is None:
        return None
    if not isinstance(st13, str):
        raise UpstreamResponseError("Upstream field 'ST13' must be a string or null.")
    cleaned = st13.strip()
    if not cleaned:
        return None
    return f"{source_url_base.rstrip('/')}/{cleaned}"


def parse_nice_classes(raw_classes: Any) -> list[int]:
    """Normalize TMview niceClass array into a list of integers."""
    if raw_classes is None:
        return []
    if not isinstance(raw_classes, list):
        raise UpstreamResponseError("Upstream field 'niceClass' must be a list or null.")

    parsed: list[int] = []
    for item in raw_classes:
        if isinstance(item, int) and not isinstance(item, bool):
            parsed.append(item)
        elif isinstance(item, str) and item.strip().isdigit():
            parsed.append(int(item.strip()))
        else:
            raise UpstreamResponseError(
                "Upstream field 'niceClass' contains a non-integer entry."
            )
    return parsed


def format_applicant(raw_applicant: Any, separator: str = "; ") -> str | None:
    """Join TMview applicantName array into a single Unicode-safe string."""
    if raw_applicant is None:
        return None
    if isinstance(raw_applicant, str):
        cleaned = raw_applicant.strip()
        return cleaned or None
    if not isinstance(raw_applicant, list):
        raise UpstreamResponseError(
            "Upstream field 'applicantName' must be a list, string, or null."
        )

    names: list[str] = []
    for entry in raw_applicant:
        if entry is None:
            continue
        if not isinstance(entry, str):
            raise UpstreamResponseError(
                "Upstream field 'applicantName' contains a non-string entry."
            )
        cleaned = entry.strip()
        if cleaned:
            names.append(cleaned)

    return separator.join(names) if names else None


def _optional_string(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise UpstreamResponseError(
            f"Upstream field '{field_name}' must be a string or null."
        )
    cleaned = value.strip()
    return cleaned or None


def validate_upstream_response(payload: Any) -> tuple[int, list[dict[str, Any]]]:
    """Validate required top-level TMview response keys and types."""
    if not isinstance(payload, dict):
        raise UpstreamResponseError("Upstream response payload must be a JSON object.")

    if "totalResults" not in payload:
        raise UpstreamResponseError("Upstream response missing required 'totalResults' field.")

    total_results = payload["totalResults"]
    if isinstance(total_results, bool) or not isinstance(total_results, int) or total_results < 0:
        raise UpstreamResponseError("Upstream field 'totalResults' must be a non-negative integer.")

    if "tradeMarks" not in payload:
        raise UpstreamResponseError("Upstream response missing required 'tradeMarks' field.")

    trademarks = payload["tradeMarks"]
    if not isinstance(trademarks, list):
        raise UpstreamResponseError("Upstream field 'tradeMarks' must be a list.")

    for item in trademarks:
        if not isinstance(item, dict):
            raise UpstreamResponseError("Upstream 'tradeMarks' entries must be JSON objects.")

    return total_results, trademarks


def transform_trademark_record(
    raw_record: dict[str, Any],
    *,
    source_url_base: str = DEFAULT_TMVIEW_SOURCE_URL_BASE,
) -> TrademarkRecord:
    """Map a single raw TMview trademark object to the normalized API record."""
    st13 = _optional_string(raw_record.get("ST13"), "ST13")
    return TrademarkRecord(
        name=_optional_string(raw_record.get("tmName"), "tmName"),
        office=_optional_string(raw_record.get("tmOffice"), "tmOffice"),
        status=_optional_string(raw_record.get("tradeMarkStatus"), "tradeMarkStatus"),
        application_number=_optional_string(
            raw_record.get("applicationNumber"), "applicationNumber"
        ),
        nice_classes=parse_nice_classes(raw_record.get("niceClass")),
        applicant=format_applicant(raw_record.get("applicantName")),
        application_date=_optional_string(
            raw_record.get("applicationDate"), "applicationDate"
        ),
        st13=st13,
        source_url=build_source_url(st13, source_url_base=source_url_base),
    )


def transform_search_response(
    payload: Any,
    *,
    query: str,
    page: int,
    egress_ip: str = "",
    source_url_base: str = DEFAULT_TMVIEW_SOURCE_URL_BASE,
    fetched_live_at: str | None = None,
) -> SearchResponse:
    """Validate and transform a raw TMview JSON payload into a SearchResponse."""
    total_results, raw_trademarks = validate_upstream_response(payload)
    records = [
        transform_trademark_record(item, source_url_base=source_url_base)
        for item in raw_trademarks
    ]
    return SearchResponse(
        query=query,
        page=page,
        total_results=total_results,
        count=len(records),
        results=records,
        egress_ip=egress_ip,
        fetched_live_at=fetched_live_at or utc_timestamp_iso(),
    )


class TMviewAdapter(TrademarkSearchAdapter):
    """Live TMview search adapter backed by HttpClient."""

    provider_name = "tmview"

    def __init__(self, config: AppConfig, http_client: HttpClient) -> None:
        self._config = config
        self._http_client = http_client

    def search(
        self,
        query: str,
        page: int = 1,
        *,
        proxy_url: str | None = None,
        egress_ip: str = "",
        deadline_monotonic: float | None = None,
    ) -> SearchResponse:
        """Execute a live paginated search against TMview via the configured proxy."""
        cleaned_query, validated_page = validate_search_input(
            query,
            page,
            max_query_length=self._config.max_query_length,
        )
        payload = build_search_payload(
            cleaned_query,
            validated_page,
            page_size=self._config.tmview_page_size,
        )
        raw_response = self._http_client.request_json(
            "POST",
            self._config.tmview_search_url,
            proxy_url=proxy_url,
            json_body=payload,
            headers=build_search_headers(),
            require_proxy=True,
            deadline_monotonic=deadline_monotonic,
        )
        return transform_search_response(
            raw_response,
            query=cleaned_query,
            page=validated_page,
            egress_ip=egress_ip,
            source_url_base=self._config.tmview_source_url_base,
        )
