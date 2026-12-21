"""C1 OAuth and tenant verification with bounded token recovery."""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Protocol

from .diagnostics import DiagnosticContext, FailureKind, diagnose_api_error
from .errors import (
    APIError,
    AuthenticationRequired,
    ScopeUpdateRequired,
    TenantPermissionError,
    ValidationError,
)
from .http import XeroAPI

UTC = timezone.utc


@dataclass(frozen=True)
class AccessToken:
    access_token: str
    token_type: str
    expires_at: datetime
    refresh_token: str | None = None

    def __post_init__(self) -> None:
        if not self.access_token or not isinstance(self.access_token, str):
            raise ValidationError("access_token must be a non-empty string")
        if self.token_type.lower() != "bearer":
            raise ValidationError("token_type must be Bearer")
        if self.expires_at.tzinfo is None:
            raise ValidationError("expires_at must be timezone-aware")

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at


def token_from_response(
    payload: Mapping[str, Any],
    now: datetime,
    *,
    require_refresh_token: bool = True,
) -> AccessToken:
    """Validate all fields used by background workers before accepting a token."""

    if not isinstance(payload, Mapping):
        raise ValidationError("Token endpoint response must be an object")
    access_token = payload.get("access_token")
    token_type = payload.get("token_type")
    expires_in = payload.get("expires_in")
    refresh_token = payload.get("refresh_token")
    if not isinstance(access_token, str) or not access_token:
        raise ValidationError("Token response is missing access_token")
    if not isinstance(token_type, str) or token_type.lower() != "bearer":
        raise ValidationError("Token response has an invalid token_type")
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or expires_in <= 0:
        raise ValidationError("Token response expires_in must be a positive integer")
    if require_refresh_token and (not isinstance(refresh_token, str) or not refresh_token):
        raise ValidationError("Token response is missing refresh_token")
    return AccessToken(
        access_token=access_token,
        token_type=token_type,
        expires_at=now + timedelta(seconds=expires_in),
        refresh_token=refresh_token,
    )


def validate_oauth_callback(
    *,
    expected_state: str,
    received_state: str,
    code: str,
    configured_redirect_uri: str,
    received_redirect_uri: str,
) -> None:
    """Fail closed on CSRF/state, missing codes, and environment mix-ups."""

    if not expected_state or not received_state or not hmac.compare_digest(expected_state, received_state):
        raise AuthenticationRequired("OAuth state does not match")
    if not code:
        raise AuthenticationRequired("OAuth callback is missing an authorization code")
    if configured_redirect_uri != received_redirect_uri:
        raise ValidationError("OAuth redirect URI does not match the configured environment")


class TokenProvider(Protocol):
    def current(self) -> AccessToken:
        ...

    def refresh(self) -> AccessToken:
        ...


@dataclass(frozen=True)
class VerificationResult:
    tenant_id: str
    connection_id: str
    tenant_name: str
    refreshed: bool


class ConnectionVerifier:
    """Verify token -> tenant membership -> tenant-scoped invoice access."""

    def __init__(
        self,
        api: XeroAPI,
        tokens: TokenProvider,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.api = api
        self.tokens = tokens
        self.now = now or (lambda: datetime.now(UTC))

    def verify(self, expected_tenant_id: str) -> VerificationResult:
        if not expected_tenant_id or not isinstance(expected_tenant_id, str):
            raise ValidationError("expected_tenant_id must be a non-empty string")
        return self._verify(expected_tenant_id, allow_refresh=True)

    def _verify(self, expected_tenant_id: str, *, allow_refresh: bool) -> VerificationResult:
        token = self.tokens.current()
        connections: list[dict[str, Any]] = []
        try:
            connections = self.api.connections(token.access_token)
            matches = [
                item
                for item in connections
                if item.get("tenantId") == expected_tenant_id
                and item.get("tenantType") == "ORGANISATION"
            ]
            if not matches:
                raise TenantPermissionError("Expected tenant is not connected to this token")
            if len(matches) != 1:
                raise ValidationError("Expected tenant has duplicate connection records")
            connection = matches[0]
            connection_id = connection.get("id")
            if not isinstance(connection_id, str) or not connection_id:
                raise ValidationError("Connection is missing id")

            # The probe is read-only and deliberately limited to one invoice.
            self.api.invoice_page(
                token.access_token,
                expected_tenant_id,
                page=1,
                page_size=1,
            )
            return VerificationResult(
                tenant_id=expected_tenant_id,
                connection_id=connection_id,
                tenant_name=str(connection.get("tenantName", "")),
                refreshed=not allow_refresh,
            )
        except APIError as error:
            diagnostic = diagnose_api_error(
                error,
                DiagnosticContext(
                    token_expired=token.is_expired(self.now()),
                    tenant_id=expected_tenant_id,
                    connected_tenant_ids=frozenset(
                        str(item.get("tenantId")) for item in connections
                    ),
                    request_url=error.response.body.get("url", "") if isinstance(error.response.body, dict) else "",
                ),
            )
            if diagnostic.kind is FailureKind.TOKEN_EXPIRED and allow_refresh:
                # Refresh exactly once; the second attempt takes the non-refresh path.
                self.tokens.refresh()
                return self._verify(expected_tenant_id, allow_refresh=False)
            if diagnostic.kind is FailureKind.SCOPE_MISSING:
                raise ScopeUpdateRequired("Invoice scope requires user re-consent") from error
            if diagnostic.kind is FailureKind.TENANT_MAPPING:
                raise TenantPermissionError(diagnostic.action) from error
            if diagnostic.kind is FailureKind.PERMISSION:
                raise TenantPermissionError(diagnostic.action) from error
            if diagnostic.kind in {
                FailureKind.CONFIGURATION,
                FailureKind.NOT_FOUND,
                FailureKind.VALIDATION,
            }:
                raise ValidationError(diagnostic.action) from error
            if diagnostic.kind in {FailureKind.RATE_LIMITED, FailureKind.TRANSIENT}:
                # Rate and transient failures are not OAuth failures; preserve status
                # and headers for the retry scheduler.
                raise
            if diagnostic.kind is FailureKind.REAUTH_REQUIRED:
                raise AuthenticationRequired(diagnostic.action) from error
            if diagnostic.kind is FailureKind.TOKEN_EXPIRED:
                raise AuthenticationRequired("Token refresh did not restore access") from error
            raise AuthenticationRequired(diagnostic.action) from error
