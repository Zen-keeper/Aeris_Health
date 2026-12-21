"""Executable C6 tests: log allowlists, alerts and token rotation."""

from datetime import datetime, timezone
import json
import threading
import unittest

from xero_sync.errors import StaleTokenWrite, ValidationError
from xero_sync.security import (
    Observability,
    RotatingTokenStore,
    SafeLogger,
    redact_text,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


class TestRedactionAndLogging(unittest.TestCase):
    def test_text_redaction_covers_auth_jwt_pem_and_url_secrets(self) -> None:
        pem = "-----BEGIN PRIVATE KEY-----\nsecret-key-material\n-----END PRIVATE KEY-----"
        text = (
            "Bearer very-secret-token Basic abcdef123456 "
            "eyJhbGciOiJ9.eyJzdWIiOiIxMjMifQ.signature "
            f"https://api.test/call?access_token=secret&tenant=1 {pem}"
        )
        redacted = redact_text(text)
        for secret in ("very-secret-token", "abcdef123456", "secret-key-material", "access_token=secret"):
            self.assertNotIn(secret, redacted)
        self.assertIn("tenant=1", redacted)

    def test_logger_uses_allowlist_and_propagates_correlation_id(self) -> None:
        logger = SafeLogger()
        correlation = logger.correlation_id()
        record = logger.log(
            "xero.sync.failed",
            correlation_id=correlation,
            tenant_id="tenant-1",
            status=401,
            access_token="secret-access",
            refresh_token="secret-refresh",
            Authorization="Bearer secret",
            request_body={"Contact": {"Name": "Real Customer"}},
            customer_email="person@example.test",
        )
        self.assertEqual(record["correlation_id"], correlation)
        self.assertEqual(record["status"], 401)
        serialised = json.dumps(logger.records)
        for secret in ("secret-access", "secret-refresh", "Bearer secret", "Real Customer", "person@example.test"):
            self.assertNotIn(secret, serialised)
        self.assertNotIn("request_body", record)
        self.assertGreaterEqual(logger.dropped_fields, 5)

    def test_correlation_ids_are_unique(self) -> None:
        self.assertNotEqual(SafeLogger.correlation_id(), SafeLogger.correlation_id())

    def test_observability_emits_threshold_alerts_and_metrics(self) -> None:
        observability = Observability(alert_thresholds={401: 2, 429: 1})
        correlation = "run-1"
        observability.record_api_status("tenant-1", 401, correlation)
        self.assertEqual(len(observability.alerts), 0)
        observability.record_api_status("tenant-1", 401, correlation)
        observability.record_api_status("tenant-1", 429, correlation)
        self.assertEqual(observability.counters["http.401"], 2)
        self.assertEqual(len(observability.alerts), 2)
        self.assertTrue(all(record["correlation_id"] == correlation for record in observability.logger.records))

    def test_sync_lag_and_retry_budget_alerts(self) -> None:
        observability = Observability(sync_lag_sla_seconds=60)
        observability.record_sync_lag("tenant-1", 61, "run-1")
        observability.record_sync_lag("tenant-1", 10, "run-1")
        observability.record_retry_exhaustion("tenant-1", "run-1")
        self.assertEqual(observability.gauges["sync_lag.tenant-1"], 10)
        self.assertEqual([a["kind"] for a in observability.alerts], ["sync_lag", "retry_budget_exhausted"])


class TestTokenRotation(unittest.TestCase):
    def setUp(self) -> None:
        self.store = RotatingTokenStore()
        self.store.save_initial("user-1", "access-1", "refresh-1", NOW)

    def test_compare_and_swap_persists_latest_rotated_token(self) -> None:
        record = self.store.compare_and_swap("user-1", 1, "access-2", "refresh-2", NOW)
        self.assertEqual(record.version, 2)
        self.assertEqual(self.store.get("user-1").refresh_token, "refresh-2")
        with self.assertRaises(StaleTokenWrite):
            self.store.compare_and_swap("user-1", 1, "stale-access", "stale-refresh", NOW)
        self.assertEqual(self.store.get("user-1").access_token, "access-2")

    def test_serialized_concurrent_refresh_does_not_lose_rotation(self) -> None:
        errors = []

        def worker() -> None:
            try:
                self.store.refresh_serialized(
                    "user-1",
                    lambda current: (
                        f"access-{current.version + 1}",
                        f"refresh-{current.version + 1}",
                    ),
                    NOW,
                )
            except Exception as error:  # pragma: no cover - assertion reports below
                errors.append(error)

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        self.assertFalse(errors)
        record = self.store.get("user-1")
        self.assertEqual(record.version, 11)
        self.assertEqual(record.refresh_token, "refresh-11")

    def test_failed_refresh_leaves_previous_token_usable(self) -> None:
        def fail(current):
            raise TimeoutError("identity service unavailable")

        with self.assertRaises(TimeoutError):
            self.store.refresh_serialized("user-1", fail, NOW)
        record = self.store.get("user-1")
        self.assertEqual(record.version, 1)
        self.assertEqual(record.refresh_token, "refresh-1")

    def test_metadata_contains_no_token_material(self) -> None:
        metadata = self.store.metadata("user-1")
        self.assertEqual(metadata["version"], 1)
        # metadata contains a datetime (updated_at), so str() is the correct
        # serialisation for this assertion rather than json.dumps().
        self.assertNotIn("access-1", str(metadata))
        self.assertNotIn("refresh-1", str(metadata))

    def test_initial_token_validation(self) -> None:
        for values in (("", "a", "r"), ("user", "", "r"), ("user", "a", "")):
            with self.subTest(values=values):
                with self.assertRaises(ValidationError):
                    self.store.save_initial(*values, NOW)


if __name__ == "__main__":
    unittest.main()
