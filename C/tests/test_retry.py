"""Executable C4 tests: headers, backoff, budgets and tenant concurrency."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import threading
import time
import unittest

from xero_sync.errors import APIError, ValidationError
from xero_sync.http import APIResponse, XeroAPI
from xero_sync.retry import (
    RateLimitScheduler,
    RetryBudget,
    RetryPolicy,
    TenantConcurrencyGate,
    parse_retry_after,
)

from C.tests.support import FakeXero

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


class TestRetryAfterParsing(unittest.TestCase):
    def test_delta_seconds_zero_negative_and_invalid(self) -> None:
        self.assertEqual(parse_retry_after("12", NOW), 12)
        self.assertEqual(parse_retry_after("0", NOW), 0)
        self.assertEqual(parse_retry_after("-10", NOW), 0)
        self.assertIsNone(parse_retry_after("not-a-delay", NOW))
        self.assertIsNone(parse_retry_after("", NOW))

    def test_http_date(self) -> None:
        value = format_datetime(NOW + timedelta(seconds=20), usegmt=True)
        self.assertEqual(parse_retry_after(value, NOW), 20)


class TestRetryPolicy(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = RetryPolicy(
            max_attempts=3,
            base_delay=2,
            max_delay=30,
            jitter=lambda upper: upper,
        )

    def test_retry_after_is_never_shortened(self) -> None:
        decision = self.policy.decide(
            APIError(APIResponse(429, headers={"retry-after": "20"})), 1, NOW
        )
        self.assertTrue(decision.retryable)
        self.assertGreaterEqual(decision.delay_seconds, 20)
        self.assertLessEqual(decision.delay_seconds, 21)

    def test_zero_retry_after_is_valid_not_treated_as_missing(self) -> None:
        decision = self.policy.decide(
            APIError(APIResponse(429, headers={"Retry-After": "0"})), 1, NOW
        )
        self.assertGreaterEqual(decision.delay_seconds, 0)
        self.assertLess(decision.delay_seconds, 2)

    def test_missing_or_malformed_header_uses_exponential_backoff(self) -> None:
        for headers in ({}, {"Retry-After": "invalid"}):
            with self.subTest(headers=headers):
                first = self.policy.decide(APIError(APIResponse(503)), 1, NOW)
                second = self.policy.decide(APIError(APIResponse(503)), 2, NOW)
                self.assertEqual(first.delay_seconds, 2.2)
                self.assertEqual(second.delay_seconds, 4.4)

    def test_organisation_offline_waits_about_five_minutes(self) -> None:
        decision = self.policy.decide(
            APIError(APIResponse(503, "The Organisation is offline")), 1, NOW
        )
        self.assertGreaterEqual(decision.delay_seconds, 300)

    def test_auth_validation_and_not_found_are_not_retried(self) -> None:
        for status in (400, 401, 403, 404, 412):
            with self.subTest(status=status):
                decision = self.policy.decide(APIError(APIResponse(status)), 1, NOW)
                self.assertFalse(decision.retryable)
                self.assertEqual(decision.delay_seconds, 0)

    def test_retry_budget_exhaustion_defers_instead_of_looping(self) -> None:
        decision = self.policy.decide(APIError(APIResponse(500)), 3, NOW)
        self.assertFalse(decision.retryable)
        self.assertTrue(decision.budget_exhausted)

    def test_scheduler_pauses_only_rate_limited_tenant(self) -> None:
        scheduler = RateLimitScheduler(self.policy)
        scheduler.observe(
            "tenant-a",
            APIError(APIResponse(429, headers={"Retry-After": "20", "X-Rate-Limit-Problem": "minute"})),
            NOW,
        )
        self.assertGreaterEqual(scheduler.delay_before("tenant-a", NOW), 20)
        self.assertEqual(scheduler.delay_before("tenant-b", NOW), 0)

    def test_application_limit_pauses_all_tenants(self) -> None:
        scheduler = RateLimitScheduler(self.policy)
        scheduler.observe(
            "tenant-a",
            APIError(
                APIResponse(
                    429,
                    headers={"Retry-After": "20", "X-Rate-Limit-Problem": "app-min"},
                )
            ),
            NOW,
        )
        self.assertGreater(scheduler.delay_before("tenant-b", NOW), 0)

    def test_daily_limit_defers_only_that_tenant_until_reset(self) -> None:
        # C4-3: day-limit 429s must defer to the reset window, not busy-retry.
        policy = RetryPolicy(
            max_attempts=3, base_delay=2, max_delay=30, jitter=lambda upper: 0.0
        )
        scheduler = RateLimitScheduler(policy)
        scheduler.observe(
            "tenant-a",
            APIError(
                APIResponse(
                    429,
                    headers={"Retry-After": "21600", "X-Rate-Limit-Problem": "day"},
                )
            ),
            NOW,
        )
        self.assertEqual(scheduler.delay_before("tenant-a", NOW), 21600)
        self.assertEqual(scheduler.delay_before("tenant-b", NOW), 0)
        self.assertEqual(scheduler.delay_before("tenant-a", NOW + timedelta(hours=7)), 0)


class TestConcurrencyAndBudget(unittest.TestCase):
    def test_per_tenant_concurrency_never_exceeds_four(self) -> None:
        gate = TenantConcurrencyGate(max_per_tenant=4)
        barrier = threading.Barrier(8)
        errors = []

        def worker() -> None:
            try:
                barrier.wait(timeout=2)
                with gate.acquire("tenant-a"):
                    time.sleep(0.03)
            except Exception as error:  # pragma: no cover - assertion reports below
                errors.append(error)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        self.assertFalse(errors)
        self.assertEqual(gate.peak("tenant-a"), 4)

    def test_shared_retry_budget_is_atomic(self) -> None:
        budget = RetryBudget(7)
        successes = []
        lock = threading.Lock()

        def worker() -> None:
            allowed = budget.consume()
            with lock:
                successes.append(allowed)

        threads = [threading.Thread(target=worker) for _ in range(30)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(successes), 7)
        self.assertEqual(budget.remaining, 0)

    def test_tenant_limit_validation(self) -> None:
        for value in (0, 6):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    TenantConcurrencyGate(value)


class TestHTTPContracts(unittest.TestCase):
    def test_modified_since_header_and_page_size_are_preserved(self) -> None:
        fake = FakeXero()
        fake.pages[1] = {"Invoices": [], "Pagination": {"pageCount": 1}}
        XeroAPI(fake).invoice_page(
            "token", "tenant-1", page=1, page_size=1000, modified_since="2026-12-20T00:00:00"
        )
        request = fake.requests[0]
        self.assertEqual(request.headers["If-Modified-Since"], "2026-12-20T00:00:00")
        self.assertEqual(request.params["pageSize"], 1000)

    def test_page_and_idempotency_validation(self) -> None:
        api = XeroAPI(FakeXero())
        for page, size in ((0, 100), (1, 0), (1, 1001)):
            with self.subTest(page=page, size=size):
                with self.assertRaises(ValidationError):
                    api.invoice_page("token", "tenant-1", page=page, page_size=size)
        with self.assertRaises(ValidationError):
            api.create_invoice("token", "tenant-1", {}, "x" * 129)

    def test_security_headers_cannot_be_overridden_by_callers(self) -> None:
        api = XeroAPI(FakeXero())
        for header in ("Authorization", "xero-tenant-id", "Idempotency-Key"):
            with self.subTest(header=header):
                with self.assertRaises(ValidationError):
                    api.request(
                        "GET",
                        "https://api.xero.com/connections",
                        access_token="token",
                        tenant_id="tenant-1",
                        extra_headers={header: "attacker-controlled"},
                    )

    def test_blank_or_non_string_tenant_id_is_rejected(self) -> None:
        api = XeroAPI(FakeXero())
        for tenant_id in ("   ", 123):
            with self.subTest(tenant_id=tenant_id):
                with self.assertRaises(ValidationError):
                    api.request(
                        "GET",
                        "https://api.xero.com/connections",
                        access_token="token",
                        tenant_id=tenant_id,
                    )


if __name__ == "__main__":
    unittest.main()
