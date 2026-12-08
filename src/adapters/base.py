"""Abstract base interface for trademark search adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod

from src.schemas import SearchResponse


class TrademarkSearchAdapter(ABC):
    """Contract implemented by public trademark search provider adapters."""

    provider_name: str

    @abstractmethod
    def search(
        self,
        query: str,
        page: int = 1,
        *,
        proxy_url: str | None = None,
        egress_ip: str = "",
        deadline_monotonic: float | None = None,
    ) -> SearchResponse:
        """Execute a live trademark search and return normalized results."""
