"""Executable C5 tests for outbox concurrency, lost responses and reconciliation."""

from datetime import datetime, timedelta, timezone
import threading
import unittest

from xero_sync.errors import (
    APIError,
    DuplicateOperation,
    ReconciliationConflict,
    ValidationError,
)
from xero_sync.http import APIResponse, XeroAPI
from xero_sync.outbox import (
    InvoiceCreator,
    MemoryOutboxStore,
    new_idempotency_key,
)

from C.tests.support import FakeXero

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def payload(order_id: str = "order-1", **changes) -> dict:
    return {
        "Reference": order_id,
        "Total": "100.00",
        "CurrencyCode": "USD",
        "Contact": {"ContactID": "contact-1"},
        **changes,
    }


def key_sequence():
    counter = {"value": 0}

    def next_key() -> str:
        counter["value"] += 1
        return f"key-{counter['value']}"

    return next_key


class SimulatedCrash(Exception):
    pass


class FailingCommitStore(MemoryOutboxStore):
    def __init__(self) -> None:
        super().__init__()
        self.fail_next_commit = True

    def mark_synced(self, record, owner: str, invoice_id: str) -> None:
        if self.fail_next_commit:
            self.fail_next_commit = False
            raise RuntimeError("database unavailable")
        super().mark_synced(record, owner, invoice_id)


class TestInvoiceCreation(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeXero()
        self.api = XeroAPI(self.fake)
        self.store = MemoryOutboxStore()
        self.creator = InvoiceCreator(self.api, self.store, key_factory=key_sequence())

    def process(self, **kwargs):
        return self.creator.process(
            "token",
            kwargs.pop("tenant_id", "tenant-1"),
            kwargs.pop("order_id", "order-1"),
            kwargs.pop("payload", payload()),
            kwargs.pop("now", NOW),
        )

    def test_successful_create_is_synced_and_replay_is_local_noop(self) -> None:
        first = self.process()
        second = self.process(now=NOW + timedelta(seconds=1))
        self.assertEqual(first.status, "SYNCED")
        self.assertEqual(second.invoice_id, first.invoice_id)
        self.assertEqual(self.fake.create_count, 1)
        self.assertEqual(len([r for r in self.fake.requests if r.method == "POST"]), 1)

    def test_response_lost_after_create_reuses_same_key(self) -> None:
        self.fake.lose_create_response = True
        first = self.process()
        self.assertEqual(first.status, "UNKNOWN")
        self.assertEqual(self.fake.create_count, 1)
        second = self.process(now=NOW + timedelta(seconds=2))
        self.assertEqual(second.status, "SYNCED")
        self.assertEqual(second.idempotency_key, first.idempotency_key)
        self.assertEqual(self.fake.create_count, 1)

    def test_timeout_before_server_receipt_is_safe_with_same_key(self) -> None:
        self.fake.create_faults.append(TimeoutError("connect timeout"))
        first = self.process()
        self.assertEqual(first.status, "UNKNOWN")
        self.assertEqual(self.fake.create_count, 0)
        second = self.process(now=NOW + timedelta(seconds=1))
        self.assertEqual(second.status, "SYNCED")
        self.assertEqual(second.idempotency_key, first.idempotency_key)
        self.assertEqual(self.fake.create_count, 1)

    def test_two_concurrent_workers_send_only_one_create(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def block_create(request) -> None:
            if request.method == "POST" and not entered.is_set():
                entered.set()
                release.wait(timeout=2)

        self.fake.before_send = block_create
        results = []

        def first_worker() -> None:
            results.append(self.process())

        thread = threading.Thread(target=first_worker)
        thread.start()
        self.assertTrue(entered.wait(timeout=1))
        second = self.process(now=NOW + timedelta(seconds=1))
        release.set()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(second.status, "IN_PROGRESS")
        self.assertEqual(results[0].status, "SYNCED")
        self.assertEqual(self.fake.create_count, 1)

    def test_same_order_with_different_body_is_rejected(self) -> None:
        self.process()
        with self.assertRaises(DuplicateOperation):
            self.process(payload=payload(Total="999"))
        self.assertEqual(self.fake.create_count, 1)

    def test_non_retryable_400_marks_failed_without_blind_retry(self) -> None:
        self.fake.create_faults.append(APIResponse(400, {"Message": "validation"}))
        with self.assertRaises(APIError):
            self.process()
        self.assertEqual(self.store.get("tenant-1", "order-1").state, "FAILED")
        result = self.process(now=NOW + timedelta(seconds=1))
        self.assertEqual(result.status, "FAILED")
        self.assertEqual(len([r for r in self.fake.requests if r.method == "POST"]), 1)

    def test_cached_500_is_replayed_then_reconciled_before_new_key(self) -> None:
        self.fake.create_faults.append(APIResponse(500, {"Message": "internal"}))
        with self.assertRaises(APIError):
            self.process()
        with self.assertRaises(APIError):
            self.process(now=NOW + timedelta(seconds=1))
        self.assertEqual(self.fake.create_count, 0)
        result = self.process(now=NOW + timedelta(minutes=7))
        self.assertEqual(result.status, "SYNCED")
        self.assertEqual(result.idempotency_key, "key-2")
        self.assertEqual(self.fake.create_count, 1)
        self.assertTrue(any("SearchTerm" in r.params for r in self.fake.requests))

    def test_expired_key_reconciles_unique_exact_invoice_without_recreating(self) -> None:
        self.fake.lose_create_response = True
        first = self.process()
        result = self.process(now=NOW + timedelta(minutes=7))
        self.assertEqual(result.status, "SYNCED")
        self.assertEqual(result.invoice_id, "invoice-1")
        self.assertEqual(result.idempotency_key, first.idempotency_key)
        self.assertEqual(self.fake.create_count, 1)

    def test_expired_key_with_confirmed_absence_rotates_key(self) -> None:
        self.fake.create_faults.append(TimeoutError("no request reached server"))
        first = self.process()
        result = self.process(now=NOW + timedelta(minutes=7))
        self.assertEqual(result.status, "SYNCED")
        self.assertNotEqual(result.idempotency_key, first.idempotency_key)
        self.assertEqual(self.fake.create_count, 1)

    def test_multiple_reconciliation_candidates_require_manual_action(self) -> None:
        self.fake.create_faults.append(TimeoutError("lost"))
        first = self.process()
        self.fake.search_results = [
            {**payload(), "InvoiceID": "a"},
            {**payload(), "InvoiceID": "b"},
        ]
        with self.assertRaises(ReconciliationConflict):
            self.process(now=NOW + timedelta(minutes=7))
        self.assertEqual(self.store.get("tenant-1", "order-1").state, "RECONCILIATION_REQUIRED")
        self.assertEqual(self.fake.create_count, 0)
        self.assertEqual(first.status, "UNKNOWN")

    def test_mismatched_amount_or_contact_is_not_auto_linked(self) -> None:
        for mutation in ({"Total": "999"}, {"Contact": {"ContactID": "other"}}):
            with self.subTest(mutation=mutation):
                self.setUp()
                self.fake.create_faults.append(TimeoutError("lost"))
                self.process()
                self.fake.search_results = [{**payload(), **mutation, "InvoiceID": "wrong"}]
                with self.assertRaises(ReconciliationConflict):
                    self.process(now=NOW + timedelta(minutes=7))
                self.assertEqual(self.fake.create_count, 0)

    def test_fuzzy_search_result_without_exact_reference_is_ignored(self) -> None:
        self.fake.create_faults.append(TimeoutError("lost"))
        self.process()
        self.fake.search_results = [{**payload("another-order"), "InvoiceID": "other"}]
        result = self.process(now=NOW + timedelta(minutes=7))
        self.assertEqual(result.status, "SYNCED")
        self.assertEqual(self.fake.create_count, 1)

    def test_candidate_without_invoice_id_is_not_linked(self) -> None:
        self.fake.create_faults.append(TimeoutError("lost"))
        self.process()
        self.fake.search_results = [payload()]
        with self.assertRaises(ReconciliationConflict):
            self.process(now=NOW + timedelta(minutes=7))

    def test_reconciliation_timeout_preserves_unknown_and_same_key(self) -> None:
        self.fake.create_faults.append(TimeoutError("lost before create"))
        first = self.process()
        self.fake.queue_fault("search", TimeoutError("search timeout"))
        result = self.process(now=NOW + timedelta(minutes=7))
        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.idempotency_key, first.idempotency_key)
        recovered = self.process(now=NOW + timedelta(minutes=7, seconds=1))
        self.assertEqual(recovered.status, "SYNCED")
        self.assertEqual(self.fake.create_count, 1)

    def test_local_commit_failure_replays_same_remote_key(self) -> None:
        self.store = FailingCommitStore()
        self.creator = InvoiceCreator(self.api, self.store, key_factory=key_sequence())
        first = self.process()
        self.assertEqual(first.status, "UNKNOWN")
        second = self.process(now=NOW + timedelta(seconds=1))
        self.assertEqual(second.status, "SYNCED")
        self.assertEqual(second.idempotency_key, first.idempotency_key)
        self.assertEqual(self.fake.create_count, 1)

    def test_crashed_sending_lease_expires_then_recovers(self) -> None:
        self.fake.create_faults.append(SimulatedCrash())
        with self.assertRaises(SimulatedCrash):
            self.process()
        immediate = self.process(now=NOW + timedelta(seconds=1))
        self.assertEqual(immediate.status, "IN_PROGRESS")
        recovered = self.process(now=NOW + timedelta(seconds=61))
        self.assertEqual(recovered.status, "SYNCED")
        self.assertEqual(self.fake.create_count, 1)

    def test_payload_validation_prevents_unsafe_create(self) -> None:
        invalid = [
            payload(Reference="other"),
            payload(Contact={}),
            payload(CurrencyCode=""),
            payload(Total="not-a-number"),
            payload(Total="NaN"),
        ]
        for body in invalid:
            with self.subTest(body=body):
                with self.assertRaises(ValidationError):
                    self.process(payload=body)
        self.assertEqual(len(self.fake.requests), 0)

    def test_tenant_outbox_records_are_isolated(self) -> None:
        first = self.process()
        second = self.process(tenant_id="tenant-2")
        self.assertNotEqual(first.idempotency_key, second.idempotency_key)
        self.assertEqual(self.fake.create_count, 2)

    def test_generated_key_is_128_hex_characters(self) -> None:
        key = new_idempotency_key()
        self.assertEqual(len(key), 128)
        int(key, 16)


if __name__ == "__main__":
    unittest.main()
