"""Deterministic failure classification for C2 and retry handling."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .errors import APIError


class FailureKind(str, Enum):
    TOKEN_EXPIRED = "token_expired"
    SCOPE_MISSING = "scope_missing"
    REAUTH_REQUIRED = "reauth_required"
    TENANT_MAPPING = "tenant_mapping"
    PERMISSION = "permission"
    CONFIGURATION = "configuration"
    NOT_FOUND = "not_found"
    VALIDATION = "validation"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    RATE_LIMITED = "rate_limited"
    TRANSIENT = "transient"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DiagnosticContext:
    token_expired: bool = False
    tenant_id: str | None = None
    connected_tenant_ids: frozenset[str] = field(default_factory=frozenset)
    request_url: str = ""


@dataclass(frozen=True)
class Diagnostic:
    kind: FailureKind
    retryable: bool
    action: str


def _body_text(body: Any) -> str:
    if isinstance(body, dict):
        return " ".join(str(value) for value in body.values()).lower()
    return str(body or "").lower()


def diagnose_api_error(error: APIError, context: DiagnosticContext) -> Diagnostic:
    """Classify without retrying; authentication recovery is handled by the caller."""

    response = error.response
    status = response.status
    authenticate = response.header("WWW-Authenticate").lower()
    body_text = _body_text(response.body)

    if status == 401:
        # Xero's FAQ has historically misspelled this value; accept both spellings.
        if "insufficient_scope" in authenticate or "insufficent_scope" in authenticate:
            return Diagnostic(FailureKind.SCOPE_MISSING, False, "request scope re-consent")
        if context.token_expired:
            return Diagnostic(FailureKind.TOKEN_EXPIRED, False, "refresh once, then retry once")
        return Diagnostic(FailureKind.REAUTH_REQUIRED, False, "mark connection for re-authorisation")

    if status == 403:
        if not context.tenant_id:
            return Diagnostic(FailureKind.TENANT_MAPPING, False, "add Xero-tenant-id")
        if context.connected_tenant_ids and context.tenant_id not in context.connected_tenant_ids:
            return Diagnostic(FailureKind.TENANT_MAPPING, False, "repair tenant mapping or reconnect")
        return Diagnostic(FailureKind.PERMISSION, False, "ask the organisation admin to fix permissions")

    if status == 404:
        content_type = response.header("Content-Type").lower()
        expected_prefix = "https://api.xero.com/api.xro/2.0/"
        if "html" in content_type or (
            context.request_url and not context.request_url.startswith(expected_prefix)
        ):
            return Diagnostic(FailureKind.CONFIGURATION, False, "fix base URL or proxy path")
        return Diagnostic(FailureKind.NOT_FOUND, False, "handle the resource as absent")

    if status == 429:
        return Diagnostic(FailureKind.RATE_LIMITED, True, "defer using Retry-After or backoff")

    if status == 400 and "idempotency key" in body_text:
        return Diagnostic(FailureKind.IDEMPOTENCY_CONFLICT, False, "inspect key and request fingerprint")
    if status in {400, 412}:
        return Diagnostic(FailureKind.VALIDATION, False, "correct the request or client configuration")
    if status in {500, 502, 503, 504}:
        return Diagnostic(FailureKind.TRANSIENT, True, "bounded retry with backoff")
    return Diagnostic(FailureKind.UNKNOWN, False, "inspect the sanitised response")
