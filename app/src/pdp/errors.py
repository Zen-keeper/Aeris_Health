"""Structured application errors shared by the service and HTTP layers.

Design decision: expected failures carry a stable machine-readable code and a
safe-to-display message. Unexpected exceptions are never converted into a
business error here; the HTTP layer maps them to a generic 500 without leaking
internals.
"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base class for expected, explicitly handled failures."""

    code = "E_APP"
    status = 500

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return {"error": payload}


class ValidationError(AppError):
    """Malformed or semantically invalid client input (400)."""

    code = "E_VALIDATION"
    status = 400


class NotFoundError(AppError):
    """A requested resource does not exist (404)."""

    code = "E_NOT_FOUND"
    status = 404


class ConflictError(AppError):
    """Base class for state conflicts (409)."""

    code = "E_CONFLICT"
    status = 409


class InsufficientStockError(ConflictError):
    """The requested quantity exceeds the currently available stock."""

    code = "E_INSUFFICIENT_STOCK"

    def __init__(self, requested: int, available: int, sku_id: str) -> None:
        super().__init__(
            f"Only {available} unit(s) of {sku_id} are available",
            details={"skuId": sku_id, "requested": requested, "available": available},
        )


class IdempotencyConflictError(ConflictError):
    """An Idempotency-Key was reused with a different request body."""

    code = "E_IDEMPOTENCY_CONFLICT"

    def __init__(self, key: str) -> None:
        # The key itself is client-generated and not secret, but we still avoid
        # echoing it back in case a caller mistakenly sends a sensitive value.
        super().__init__("Idempotency-Key was reused with a different request")
