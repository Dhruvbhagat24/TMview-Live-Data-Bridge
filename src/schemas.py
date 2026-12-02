"""Output data schemas matching the official TMview Live Data Bridge contract."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any


def utc_timestamp_iso() -> str:
    """Return a timezone-aware UTC ISO 8601 timestamp."""
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class TrademarkRecord:
    """Normalized trademark item returned inside the /search results array."""

    name: str | None
    office: str | None
    status: str | None
    application_number: str | None
    nice_classes: list[int]
    applicant: str | None
    application_date: str | None
    st13: str | None
    source_url: str | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize record to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True)
class SearchResponse:
    """Exact top-level payload returned by GET /search."""

    query: str
    page: int
    total_results: int
    count: int
    results: list[TrademarkRecord]
    egress_ip: str
    fetched_live_at: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize full search response to a JSON-compatible dictionary."""
        return {
            "query": self.query,
            "page": self.page,
            "total_results": self.total_results,
            "count": self.count,
            "results": [item.to_dict() for item in self.results],
            "egress_ip": self.egress_ip,
            "fetched_live_at": self.fetched_live_at,
        }
