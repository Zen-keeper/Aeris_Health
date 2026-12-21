"""Executable C1/C2 tests: OAuth, tenant selection and diagnostic decision tables."""

from datetime import datetime, timedelta, timezone
import unittest

from xero_sync.connection import (
    AccessToken,
    ConnectionVerifier,
    token_from_response,
    validate_oauth_callback,
)
from xero_sync.diagnostics import DiagnosticContext, FailureKind, diagnose_api_error
from xero_sync.errors import (
    APIError,
    AuthenticationRequired,
    ScopeUpdateRequired,
    TenantPermissionError,
    ValidationError,
)
from xero_sync.http import APIResponse, XeroAPI

from C.tests.support import FakeTokenProvider, FakeXero

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def make_token(value: str = "token", *, expired: bool = False) -> AccessToken:
    return AccessToken(
        value,
        "Bearer",
        NOW + timedelta(seconds=-1 if expired else 1800),
        "refresh-token",
    )


class TestTokenAndCallbackValidation(unittest.TestCase):
    def test_valid_token_response(self) -> None:
        token = token_from_response(
            {
                "access_token": "a",
                "token_type": "Bearer",
                "expires_in": 1800,
                "refresh_token": "r",
            },
            NOW,
        )
        self.assertEqual(token.access_token, "a")
        self.assertEqual(token.expires_at, NOW + timedelta(minutes=30))

    def test_invalid_token_responses_fail_closed(self) -> None:
        valid = {
            "access_token": "a",
            "token_type": "Bearer",
            "expires_in": 1800,
            "refresh_token": "r",
        }
        mutations = [
            {"access_token": ""},
            {"token_type": "MAC"},
            {"expires_in": 0},
            {"expires_in": True},
            {"refresh_token": None},
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValidationError):
                    token_from_response({**valid, **mutation}, NOW)

    def test_oauth_callback_validates_state_code_and_redirect(self) -> None:
        validate_oauth_callback(
            expected_state="state",
            received_state="state",
            code="code",
            configured_redirect_uri="https://app.test/callback",
            received_redirect_uri="https://app.test/callback",
        )
        invalid_cases = [
            {"received_state": "attacker"},
            {"code": ""},
            {"received_redirect_uri": "https://other.test/callback"},
        ]
        base = {
            "expected_state": "state",
            "received_state": "state",
            "code": "code",
            "configured_redirect_uri": "https://app.test/callback",
            "received_redirect_uri": "https://app.test/callback",
        }
        for mutation in invalid_cases:
            with self.subTest(mutation=mutation):
                with self.assertRaises((AuthenticationRequired, ValidationError)):
                    validate_oauth_callback(**{**base, **mutation})


class TestConnectionVerification(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeXero()
        self.api = XeroAPI(self.fake)
        self.provider = FakeTokenProvider([make_token()])

    def verifier(self) -> ConnectionVerifier:
        return ConnectionVerifier(self.api, self.provider, now=lambda: NOW)

    def test_success_uses_connections_then_single_invoice_probe(self) -> None:
        result = self.verifier().verify("tenant-1")
        self.assertEqual(result.connection_id, "connection-1")
        self.assertFalse(result.refreshed)
        self.assertEqual(len(self.fake.requests), 2)
        connection_request, probe = self.fake.requests
        self.assertNotIn("Xero-tenant-id", connection_request.headers)
        self.assertEqual(probe.headers["Xero-tenant-id"], "tenant-1")
        self.assertEqual(probe.params["page"], 1)
        self.assertEqual(probe.params["pageSize"], 1)

    def test_same_name_different_tenant_is_rejected(self) -> None:
        self.fake.connections_body[0]["tenantName"] = "Expected Name"
        with self.assertRaises(TenantPermissionError):
            self.verifier().verify("tenant-other")
        self.assertEqual(len(self.fake.requests), 1)

    def test_duplicate_tenant_connections_are_rejected(self) -> None:
        self.fake.connections_body.append(dict(self.fake.connections_body[0]))
        with self.assertRaises(ValidationError):
            self.verifier().verify("tenant-1")

    def test_expired_token_refreshes_exactly_once_then_succeeds(self) -> None:
        self.fake.valid_tokens = {"fresh"}
        self.provider = FakeTokenProvider(
            [make_token("expired", expired=True), make_token("fresh")]
        )
        result = self.verifier().verify("tenant-1")
        self.assertTrue(result.refreshed)
        self.assertEqual(self.provider.refresh_count, 1)
        # The expired token is rejected by the first (/connections) call, so the
        # refresh happens there: 1 failed call + the 2-call sequence on the new
        # token. Four calls would be expected only if the probe (not /connections)
        # were the first call to return 401 -- see the test below.
        self.assertEqual(len(self.fake.requests), 3)
        self.assertEqual(
            [request.headers["Authorization"] for request in self.fake.requests],
            ["Bearer expired", "Bearer fresh", "Bearer fresh"],
        )

    def test_expired_token_at_probe_refreshes_and_retries_full_sequence(self) -> None:
        self.fake.valid_tokens = {"stale", "fresh"}
        self.provider = FakeTokenProvider(
            [make_token("stale", expired=True), make_token("fresh")]
        )
        # /connections accepts the stale token; only the tenant-scoped probe 401s.
        self.fake.queue_fault("invoices:1", APIResponse(401, {"error": "expired"}))
        result = self.verifier().verify("tenant-1")
        self.assertTrue(result.refreshed)
        self.assertEqual(self.provider.refresh_count, 1)
        self.assertEqual(len(self.fake.requests), 4)
        self.assertEqual(
            [request.headers["Authorization"] for request in self.fake.requests],
            ["Bearer stale", "Bearer stale", "Bearer fresh", "Bearer fresh"],
        )

    def test_second_401_after_refresh_does_not_loop(self) -> None:
        self.fake.valid_tokens = {"fresh"}
        self.provider = FakeTokenProvider(
            [make_token("expired", expired=True), make_token("fresh", expired=True)]
        )
        # The fresh token is accepted, so explicitly reject the probe after refresh.
        self.fake.queue_fault("connections", APIResponse(401, {"error": "expired"}))
        self.fake.queue_fault("connections", APIResponse(401, {"error": "revoked"}))
        with self.assertRaises(AuthenticationRequired):
            self.verifier().verify("tenant-1")
        self.assertEqual(self.provider.refresh_count, 1)
        self.assertEqual(len(self.fake.requests), 2)

    def test_insufficient_scope_requires_reconsent_not_refresh(self) -> None:
        self.fake.queue_fault(
            "invoices:1",
            APIResponse(401, {"error": "scope"}, {"WWW-Authenticate": "insufficent_scope"}),
        )
        with self.assertRaises(ScopeUpdateRequired):
            self.verifier().verify("tenant-1")
        self.assertEqual(self.provider.refresh_count, 0)

    def test_tenant_permission_403_is_not_automatically_retried(self) -> None:
        self.fake.queue_fault("invoices:1", APIResponse(403, {"error": "forbidden"}))
        with self.assertRaises(TenantPermissionError):
            self.verifier().verify("tenant-1")
        self.assertEqual(len(self.fake.requests), 2)

    def test_gateway_html_404_is_configuration_error(self) -> None:
        self.fake.queue_fault(
            "invoices:1",
            APIResponse(404, "not found", {"Content-Type": "text/html"}),
        )
        with self.assertRaises(ValidationError):
            self.verifier().verify("tenant-1")

    def test_rate_limit_preserves_api_error_for_retry_scheduler(self) -> None:
        self.fake.queue_fault("invoices:1", APIResponse(429, {}, {"Retry-After": "12"}))
        with self.assertRaises(APIError) as caught:
            self.verifier().verify("tenant-1")
        self.assertEqual(caught.exception.status, 429)


class TestDiagnosticDecisionTable(unittest.TestCase):
    def diagnostic(self, response: APIResponse, **context) -> FailureKind:
        return diagnose_api_error(APIError(response), DiagnosticContext(**context)).kind

    def test_401_branches(self) -> None:
        self.assertEqual(
            self.diagnostic(APIResponse(401), token_expired=True),
            FailureKind.TOKEN_EXPIRED,
        )
        self.assertEqual(self.diagnostic(APIResponse(401)), FailureKind.REAUTH_REQUIRED)
        for header in ("insufficient_scope", "INSUFFICENT_SCOPE"):
            with self.subTest(header=header):
                self.assertEqual(
                    self.diagnostic(APIResponse(401, headers={"WWW-Authenticate": header})),
                    FailureKind.SCOPE_MISSING,
                )

    def test_403_distinguishes_mapping_and_role(self) -> None:
        self.assertEqual(self.diagnostic(APIResponse(403)), FailureKind.TENANT_MAPPING)
        self.assertEqual(
            self.diagnostic(
                APIResponse(403), tenant_id="wrong", connected_tenant_ids=frozenset({"right"})
            ),
            FailureKind.TENANT_MAPPING,
        )
        self.assertEqual(
            self.diagnostic(
                APIResponse(403), tenant_id="right", connected_tenant_ids=frozenset({"right"})
            ),
            FailureKind.PERMISSION,
        )

    def test_404_distinguishes_proxy_configuration_and_missing_resource(self) -> None:
        self.assertEqual(
            self.diagnostic(APIResponse(404, headers={"Content-Type": "text/html"})),
            FailureKind.CONFIGURATION,
        )
        self.assertEqual(
            self.diagnostic(APIResponse(404), request_url="https://wrong.test/Invoices"),
            FailureKind.CONFIGURATION,
        )
        self.assertEqual(
            self.diagnostic(
                APIResponse(404), request_url="https://api.xero.com/api.xro/2.0/Invoices/missing"
            ),
            FailureKind.NOT_FOUND,
        )

    def test_non_retryable_and_transient_codes(self) -> None:
        cases = [
            (APIResponse(400, {"Message": "invalid"}), FailureKind.VALIDATION),
            (APIResponse(400, {"Message": "Idempotency Key conflict"}), FailureKind.IDEMPOTENCY_CONFLICT),
            (APIResponse(412), FailureKind.VALIDATION),
            (APIResponse(429), FailureKind.RATE_LIMITED),
            (APIResponse(500), FailureKind.TRANSIENT),
            (APIResponse(503), FailureKind.TRANSIENT),
        ]
        for response, expected in cases:
            with self.subTest(status=response.status, expected=expected):
                self.assertEqual(self.diagnostic(response), expected)


if __name__ == "__main__":
    unittest.main()
