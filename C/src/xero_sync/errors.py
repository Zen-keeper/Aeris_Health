"""Domain errors with safe, machine-readable categories.

Raw response bodies and headers are retained on APIError for diagnostics, but callers
must pass them through the security redactor before logging.
"""

from __future__ import annotations

from typing import Any


class IntegrationError(Exception):
    """Base class for expected integration failures."""

    code = "E_INTEGRATION"


class ValidationError(IntegrationError):
    """Input or remote response violates the component contract."""

    code = "E_VALIDATION"


class AuthenticationRequired(IntegrationError):
    """The user must authorise the connection again."""

    code = "E_REAUTH_REQUIRED"


class ScopeUpdateRequired(IntegrationError):
    """The token needs a newly consented granular scope."""

    code = "E_SCOPE_UPDATE_REQUIRED"


class TenantPermissionError(IntegrationError):
    """The tenant mapping or user permissions are not usable."""

    code = "E_TENANT_PERMISSION"


class ReconciliationConflict(IntegrationError):
    """Automatic invoice linking would be ambiguous or unsafe."""

    code = "E_RECONCILIATION_CONFLICT"


class StaleTokenWrite(IntegrationError):
    """A concurrent token refresh tried to overwrite a newer token version."""

    code = "E_STALE_TOKEN_WRITE"


class DuplicateOperation(IntegrationError):
    """An outbox operation was reused with a different request payload."""

    code = "E_DUPLICATE_OPERATION_CONFLICT"


class APIError(IntegrationError):
    """A non-success response returned by Xero or an intermediate gateway."""

    code = "E_XERO_API"

    def __init__(self, response: Any, message: str | None = None) -> None:
        self.response = response
        self.status = response.status
        super().__init__(message or f"Xero API returned HTTP {self.status}")

    @property
    def headers(self) -> dict[str, str]:
        return self.response.normalized_headers

    @property
    def body(self) -> Any:
        return self.response.body
