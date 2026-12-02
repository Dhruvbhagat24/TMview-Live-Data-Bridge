"""Domain-specific exceptions for the TMview Live Data Bridge."""

from __future__ import annotations


class BridgeError(Exception):
    """Base exception carrying an HTTP-safe status code and error identifier."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 500,
        error_code: str = "internal_error",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


class ValidationError(BridgeError):
    """Raised when client query parameters are missing or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=400, error_code="invalid_request")


class NotFoundError(BridgeError):
    """Raised when an unknown application route is requested."""

    def __init__(self, message: str = "Route not found.") -> None:
        super().__init__(message, status_code=404, error_code="not_found")


class MethodNotAllowedError(BridgeError):
    """Raised when an unsupported HTTP method is used on a valid route."""

    def __init__(self, message: str = "Method not allowed.") -> None:
        super().__init__(message, status_code=405, error_code="method_not_allowed")


class ConfigurationError(BridgeError):
    """Raised when required runtime or proxy configuration is missing or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=503, error_code="configuration_error")


class UnverifiedIntegrationError(BridgeError):
    """Raised when an unverified upstream capability is invoked."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=501, error_code="not_implemented")


class UpstreamAccessDeniedError(BridgeError):
    """Raised when the upstream portal rejects access (e.g., HTTP 403)."""

    def __init__(self, message: str = "Upstream portal denied the request (HTTP 403).") -> None:
        super().__init__(message, status_code=502, error_code="upstream_access_denied")


class UpstreamRateLimitError(BridgeError):
    """Raised when the upstream portal throttles requests (HTTP 429)."""

    def __init__(
        self,
        message: str = "Upstream portal rate limit exceeded (HTTP 429).",
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message, status_code=429, error_code="upstream_rate_limited")
        self.retry_after = retry_after


class UpstreamTimeoutError(BridgeError):
    """Raised when an upstream or proxy request times out."""

    def __init__(self, message: str = "Upstream request timed out.") -> None:
        super().__init__(message, status_code=504, error_code="upstream_timeout")


class UpstreamConnectionError(BridgeError):
    """Raised when the proxy or upstream host cannot be reached."""

    def __init__(self, message: str = "Failed to connect via outbound proxy.") -> None:
        super().__init__(message, status_code=503, error_code="upstream_connection_error")


class UpstreamResponseError(BridgeError):
    """Raised when the upstream returns non-JSON, malformed data, or 5xx errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=502, error_code="upstream_bad_response")
