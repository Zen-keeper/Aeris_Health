"""Executable C3 tests for resumability, idempotent upserts and failure isolation."""

from datetime import datetime, timedelta, timezone
import threading
import unittest

from xero_sync.errors import APIError, ValidationError
from xero_sync.http import APIResponse, XeroAPI
from xero_sync.sync import IncrementalSync, MemorySyncRepository, SyncCheckpoint

from C.tests.support import FakeXero

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def invoice(number: int, **changes) -> dict:
    return {
        "InvoiceID": f"invoice-{number}",
        "InvoiceNumber": f"INV-{number:04d}",
        "UpdatedDateUTC": "2026-12-20T00:00:00",
        **changes,
    }


class SimulatedCrash(Exception):
    pass


class TestIncrementalSync(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeXero()
        self.api = XeroAPI(self.fake)
        self.repo = MemorySyncRepository()

    def sync(self, **kwargs) -> IncrementalSync:
        if "page_size" in kwargs:
            return IncrementalSync(self.api, self.repo, overlap_seconds=300, **kwargs)
        return IncrementalSync(self.api, self.repo, page_size=2, overlap_seconds=300, **kwargs)

    def test_multi_page_sync_commits_all_pages_then_advances_cursor(self) -> None:
        self.fake.pages = {
            1: {"Invoices": [invoice(1), invoice(2)], "Pagination": {"pageCount": 2}},
            2: {"Invoices": [invoice(3)], "Pagination": {"pageCount": 2}},
        }
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.status, "OK")
        self.assertEqual(result.pages_committed, 2)
        self.assertEqual(set(self.repo.invoices("tenant-1")), {"invoice-1", "invoice-2", "invoice-3"})
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)
        self.assertIsNone(self.repo.checkpoint("tenant-1"))

    def test_empty_tenant_is_successful_and_cursor_advances(self) -> None:
        self.fake.pages[1] = {"Invoices": [], "Pagination": {"pageCount": 0}}
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.status, "OK")
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_incremental_window_uses_cursor_minus_overlap(self) -> None:
        self.fake.pages[1] = {"Invoices": [invoice(1)], "Pagination": {"pageCount": 1}}
        self.sync().sync_tenant("token", "tenant-1", NOW)
        second_now = NOW + timedelta(minutes=10)
        self.sync().sync_tenant("token", "tenant-1", second_now)
        second_request = self.fake.requests[-1]
        self.assertEqual(
            second_request.headers["If-Modified-Since"],
            (NOW - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S"),
        )

    def test_first_sync_start_is_explicit_and_utc_formatted(self) -> None:
        start = datetime(2026, 1, 1, 1, 2, 3, tzinfo=timezone.utc)
        self.fake.pages[1] = {"Invoices": [], "Pagination": {"pageCount": 0}}
        self.sync().sync_tenant("token", "tenant-1", NOW, first_sync_start=start)
        self.assertEqual(
            self.fake.requests[0].headers["If-Modified-Since"], "2026-01-01T01:02:03"
        )

    def test_crash_after_page_commit_resumes_at_next_page(self) -> None:
        self.fake.pages = {
            1: {"Invoices": [invoice(1)], "Pagination": {"pageCount": 2}},
            2: {"Invoices": [invoice(2)], "Pagination": {"pageCount": 2}},
        }
        crashed = {"value": False}

        def crash_once(checkpoint: SyncCheckpoint) -> None:
            if not crashed["value"]:
                crashed["value"] = True
                raise SimulatedCrash()

        service = self.sync(after_page_commit=crash_once)
        with self.assertRaises(SimulatedCrash):
            service.sync_tenant("token", "tenant-1", NOW)
        checkpoint = self.repo.checkpoint("tenant-1")
        self.assertEqual(checkpoint.next_page, 2)
        self.assertIsNone(self.repo.cursor("tenant-1"))

        result = service.sync_tenant("token", "tenant-1", NOW + timedelta(minutes=1))
        self.assertEqual(result.pages_committed, 1)
        self.assertEqual(set(self.repo.invoices("tenant-1")), {"invoice-1", "invoice-2"})
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_crash_after_last_page_commit_finishes_without_refetch(self) -> None:
        self.fake.pages[1] = {"Invoices": [invoice(1)], "Pagination": {"pageCount": 1}}
        crashed = {"value": False}

        def crash_once(checkpoint: SyncCheckpoint) -> None:
            if not crashed["value"]:
                crashed["value"] = True
                raise SimulatedCrash()

        service = self.sync(after_page_commit=crash_once)
        with self.assertRaises(SimulatedCrash):
            service.sync_tenant("token", "tenant-1", NOW)
        request_count = len(self.fake.requests)
        result = service.sync_tenant("token", "tenant-1", NOW + timedelta(minutes=1))
        self.assertEqual(result.status, "OK")
        self.assertEqual(len(self.fake.requests), request_count)
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_page_500_or_429_does_not_advance_cursor_and_can_resume(self) -> None:
        for status in (500, 429):
            with self.subTest(status=status):
                self.setUp()
                self.fake.pages[1] = {"Invoices": [invoice(1)], "Pagination": {"pageCount": 1}}
                self.fake.queue_fault("invoices:1", APIResponse(status))
                with self.assertRaises(APIError):
                    self.sync().sync_tenant("token", "tenant-1", NOW)
                self.assertIsNone(self.repo.cursor("tenant-1"))
                self.assertEqual(self.repo.checkpoint("tenant-1").next_page, 1)
                result = self.sync().sync_tenant("token", "tenant-1", NOW)
                self.assertEqual(result.status, "OK")
                self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_overlap_duplicates_are_upserted(self) -> None:
        self.fake.pages[1] = {
            "Invoices": [invoice(1), invoice(1, Total=200)],
            "Pagination": {"pageCount": 1},
        }
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.duplicates_skipped, 1)
        self.assertEqual(len(self.repo.invoices("tenant-1")), 1)
        self.assertEqual(self.repo.invoices("tenant-1")["invoice-1"]["Total"], 200)

    def test_invalid_invoice_is_quarantined_without_blocking_valid_rows(self) -> None:
        invalid = {"InvoiceNumber": "missing-id"}
        self.fake.pages[1] = {"Invoices": [invoice(1), invalid], "Pagination": {"pageCount": 1}}
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.invoices_written, 1)
        self.assertEqual(result.quarantined, 1)
        self.assertEqual(len(self.repo.dead_letters("tenant-1")), 1)
        self.assertEqual(self.repo.dead_letters("tenant-1")[0].payload, invalid)
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_same_invoice_id_in_different_tenants_is_isolated(self) -> None:
        self.fake.pages[1] = {"Invoices": [invoice(1)], "Pagination": {"pageCount": 1}}
        self.sync().sync_tenant("token", "tenant-1", NOW)
        self.sync().sync_tenant("token", "tenant-2", NOW)
        self.assertEqual(len(self.repo.invoices("tenant-1")), 1)
        self.assertEqual(len(self.repo.invoices("tenant-2")), 1)
        self.assertIsNot(self.repo.invoices("tenant-1"), self.repo.invoices("tenant-2"))

    def test_active_lease_skips_concurrent_worker(self) -> None:
        self.repo.acquire_lease("tenant-1", "other", NOW, 60)
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.status, "LOCKED")
        self.assertEqual(len(self.fake.requests), 0)

    def test_expired_lease_can_be_reclaimed(self) -> None:
        self.repo.acquire_lease("tenant-1", "crashed", NOW - timedelta(minutes=2), 60)
        self.fake.pages[1] = {"Invoices": [], "Pagination": {"pageCount": 0}}
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.status, "OK")

    def test_two_real_threads_have_only_one_active_tenant_run(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def block_first_page(request) -> None:
            if request.method == "GET" and not entered.is_set():
                entered.set()
                release.wait(timeout=2)

        self.fake.before_send = block_first_page
        self.fake.pages[1] = {"Invoices": [], "Pagination": {"pageCount": 0}}
        results = []

        def first_worker() -> None:
            results.append(self.sync().sync_tenant("token", "tenant-1", NOW))

        thread = threading.Thread(target=first_worker)
        thread.start()
        self.assertTrue(entered.wait(timeout=1))
        second = self.sync().sync_tenant("token", "tenant-1", NOW)
        release.set()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(second.status, "LOCKED")
        self.assertEqual(results[0].status, "OK")

    def test_page_count_change_fails_without_advancing_cursor(self) -> None:
        self.fake.pages = {
            1: {"Invoices": [invoice(1)], "Pagination": {"pageCount": 2}},
            2: {"Invoices": [invoice(2)], "Pagination": {"pageCount": 3}},
        }
        with self.assertRaises(ValidationError):
            self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertIsNone(self.repo.cursor("tenant-1"))
        self.assertEqual(self.repo.checkpoint("tenant-1").next_page, 2)

    def test_empty_page_fallback_without_pagination_metadata(self) -> None:
        self.fake.pages = {
            1: {"Invoices": [invoice(1)]},
            2: {"Invoices": []},
        }
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.pages_committed, 2)
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_malformed_page_fails_before_partial_invoice_write(self) -> None:
        self.fake.pages[1] = {"Invoices": [{"InvoiceID": "ok"}, "bad"]}
        result = self.sync().sync_tenant("token", "tenant-1", NOW)
        self.assertEqual(result.quarantined, 1)
        self.fake.pages[1] = {"unexpected": []}
        with self.assertRaises(ValidationError):
            self.sync().sync_tenant("token", "tenant-1", NOW + timedelta(minutes=1))
        self.assertEqual(self.repo.cursor("tenant-1"), NOW)

    def test_input_validation_rejects_bad_page_size_and_naive_time(self) -> None:
        with self.assertRaises(ValidationError):
            self.sync(page_size=1001)
        with self.assertRaises(ValidationError):
            self.sync().sync_tenant("token", "tenant-1", datetime(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
