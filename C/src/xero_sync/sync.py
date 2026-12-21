"""C3 resumable, at-least-once incremental invoice synchronisation."""

from __future__ import annotations

import copy
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol

from .errors import ValidationError
from .http import XeroAPI

UTC = timezone.utc


def format_modified_since(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValidationError("Sync timestamps must be timezone-aware")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


@dataclass(frozen=True)
class SyncCheckpoint:
    run_id: str
    window_start: datetime | None
    window_end: datetime
    next_page: int = 1
    page_count: int | None = None


@dataclass(frozen=True)
class DeadLetter:
    record_id: str
    tenant_id: str
    payload: Any
    reason: str


@dataclass(frozen=True)
class SyncResult:
    status: str
    run_id: str | None
    pages_committed: int
    invoices_written: int
    duplicates_skipped: int
    quarantined: int
    cursor: datetime | None


@dataclass
class _Lease:
    owner: str
    expires_at: datetime


class SyncRepository(Protocol):
    def cursor(self, tenant_id: str) -> datetime | None: ...
    def checkpoint(self, tenant_id: str) -> SyncCheckpoint | None: ...
    def create_checkpoint(self, tenant_id: str, checkpoint: SyncCheckpoint) -> None: ...
    def commit_page(
        self,
        tenant_id: str,
        checkpoint: SyncCheckpoint,
        invoices: list[dict[str, Any]],
        dead_letters: list[DeadLetter],
        next_page: int,
        page_count: int | None,
    ) -> tuple[int, int]: ...
    def complete(self, tenant_id: str, checkpoint: SyncCheckpoint) -> datetime: ...
    def acquire_lease(self, tenant_id: str, owner: str, now: datetime, ttl_seconds: int) -> bool: ...
    def release_lease(self, tenant_id: str, owner: str) -> None: ...


class MemorySyncRepository:
    """Thread-safe repository with atomic page+checkpoint commits.

    It models the transaction boundary required from a production database. A page
    commit either updates invoices, DLQ entries and the checkpoint together, or raises
    before changing any of them.
    """

    def __init__(self) -> None:
        self._cursors: dict[str, datetime] = {}
        self._checkpoints: dict[str, SyncCheckpoint] = {}
        self._invoices: dict[str, dict[str, dict[str, Any]]] = {}
        self._dead_letters: dict[str, list[DeadLetter]] = {}
        self._leases: dict[str, _Lease] = {}
        self._lock = threading.RLock()

    def cursor(self, tenant_id: str) -> datetime | None:
        with self._lock:
            return self._cursors.get(tenant_id)

    def checkpoint(self, tenant_id: str) -> SyncCheckpoint | None:
        with self._lock:
            return self._checkpoints.get(tenant_id)

    def create_checkpoint(self, tenant_id: str, checkpoint: SyncCheckpoint) -> None:
        with self._lock:
            if tenant_id in self._checkpoints:
                raise ValidationError("A sync checkpoint already exists")
            self._checkpoints[tenant_id] = checkpoint

    def commit_page(
        self,
        tenant_id: str,
        checkpoint: SyncCheckpoint,
        invoices: list[dict[str, Any]],
        dead_letters: list[DeadLetter],
        next_page: int,
        page_count: int | None,
    ) -> tuple[int, int]:
        with self._lock:
            current = self._checkpoints.get(tenant_id)
            if current != checkpoint:
                raise ValidationError("Checkpoint changed before page commit")
            if next_page != checkpoint.next_page + 1:
                raise ValidationError("Pages must commit sequentially")

            # Build all changes before mutating repository state.
            target = self._invoices.setdefault(tenant_id, {})
            updates = {item["InvoiceID"]: copy.deepcopy(item) for item in invoices}
            dead_letter_updates = copy.deepcopy(dead_letters)
            # Count both duplicates collapsed inside this page and rows that were
            # already present from an earlier (overlapping) window.
            duplicates = (len(invoices) - len(updates)) + sum(
                1 for invoice_id in updates if invoice_id in target
            )
            new_checkpoint = SyncCheckpoint(
                run_id=checkpoint.run_id,
                window_start=checkpoint.window_start,
                window_end=checkpoint.window_end,
                next_page=next_page,
                page_count=page_count,
            )
            target.update(updates)
            self._dead_letters.setdefault(tenant_id, []).extend(dead_letter_updates)
            self._checkpoints[tenant_id] = new_checkpoint
            return len(updates), duplicates

    def complete(self, tenant_id: str, checkpoint: SyncCheckpoint) -> datetime:
        with self._lock:
            if self._checkpoints.get(tenant_id) != checkpoint:
                raise ValidationError("Checkpoint changed before completion")
            self._cursors[tenant_id] = checkpoint.window_end
            del self._checkpoints[tenant_id]
            return checkpoint.window_end

    def acquire_lease(self, tenant_id: str, owner: str, now: datetime, ttl_seconds: int) -> bool:
        if ttl_seconds <= 0:
            raise ValidationError("Lease TTL must be positive")
        with self._lock:
            lease = self._leases.get(tenant_id)
            if lease and lease.owner != owner and lease.expires_at > now:
                return False
            self._leases[tenant_id] = _Lease(owner, now + timedelta(seconds=ttl_seconds))
            return True

    def release_lease(self, tenant_id: str, owner: str) -> None:
        with self._lock:
            lease = self._leases.get(tenant_id)
            if lease and lease.owner == owner:
                del self._leases[tenant_id]

    def invoices(self, tenant_id: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._invoices.get(tenant_id, {}))

    def dead_letters(self, tenant_id: str) -> list[DeadLetter]:
        with self._lock:
            return copy.deepcopy(self._dead_letters.get(tenant_id, []))


class IncrementalSync:
    def __init__(
        self,
        api: XeroAPI,
        repository: SyncRepository,
        *,
        page_size: int = 100,
        overlap_seconds: int = 300,
        lease_seconds: int = 300,
        max_pages: int = 100_000,
        after_page_commit: Callable[[SyncCheckpoint], None] | None = None,
    ) -> None:
        if not 1 <= page_size <= 1000:
            raise ValidationError("page_size must be 1..1000")
        if overlap_seconds < 0 or max_pages < 1:
            raise ValidationError("Invalid overlap or page limit")
        self.api = api
        self.repository = repository
        self.page_size = page_size
        self.overlap_seconds = overlap_seconds
        self.lease_seconds = lease_seconds
        self.max_pages = max_pages
        self.after_page_commit = after_page_commit

    def sync_tenant(
        self,
        access_token: str,
        tenant_id: str,
        now: datetime,
        *,
        first_sync_start: datetime | None = None,
    ) -> SyncResult:
        if now.tzinfo is None:
            raise ValidationError("now must be timezone-aware")
        owner = uuid.uuid4().hex
        if not self.repository.acquire_lease(tenant_id, owner, now, self.lease_seconds):
            return SyncResult("LOCKED", None, 0, 0, 0, 0, self.repository.cursor(tenant_id))
        pages = written = duplicates = quarantined = 0
        run_id: str | None = None
        try:
            checkpoint = self.repository.checkpoint(tenant_id)
            if checkpoint is None:
                cursor = self.repository.cursor(tenant_id)
                if cursor is not None:
                    window_start: datetime | None = cursor - timedelta(seconds=self.overlap_seconds)
                else:
                    window_start = first_sync_start
                checkpoint = SyncCheckpoint(uuid.uuid4().hex, window_start, now)
                self.repository.create_checkpoint(tenant_id, checkpoint)
            run_id = checkpoint.run_id

            while True:
                if checkpoint.next_page > self.max_pages:
                    raise ValidationError("Maximum page count exceeded")
                if checkpoint.page_count is not None and checkpoint.next_page > checkpoint.page_count:
                    cursor = self.repository.complete(tenant_id, checkpoint)
                    return SyncResult("OK", run_id, pages, written, duplicates, quarantined, cursor)

                page_number = checkpoint.next_page
                body = self.api.invoice_page(
                    access_token,
                    tenant_id,
                    page=page_number,
                    page_size=self.page_size,
                    modified_since=(
                        format_modified_since(checkpoint.window_start)
                        if checkpoint.window_start is not None
                        else None
                    ),
                )
                raw_invoices = body["Invoices"]
                page_count = self._page_count(body, checkpoint.page_count)
                valid: list[dict[str, Any]] = []
                invalid: list[DeadLetter] = []
                for index, invoice in enumerate(raw_invoices):
                    try:
                        valid.append(self._validate_invoice(invoice))
                    except ValidationError as error:
                        invalid.append(
                            DeadLetter(
                                record_id=f"{checkpoint.run_id}:{page_number}:{index}",
                                tenant_id=tenant_id,
                                payload=copy.deepcopy(invoice),
                                reason=str(error),
                            )
                        )
                count, duplicate_count = self.repository.commit_page(
                    tenant_id,
                    checkpoint,
                    valid,
                    invalid,
                    next_page=page_number + 1,
                    page_count=page_count,
                )
                pages += 1
                written += count
                duplicates += duplicate_count
                quarantined += len(invalid)
                checkpoint = self.repository.checkpoint(tenant_id)
                if checkpoint is None:  # Defensive guard for custom repositories.
                    raise ValidationError("Checkpoint disappeared after page commit")
                if self.after_page_commit:
                    self.after_page_commit(checkpoint)

                # Empty-page fallback supports responses without Pagination metadata.
                if page_count is None and not raw_invoices:
                    cursor = self.repository.complete(tenant_id, checkpoint)
                    return SyncResult("OK", run_id, pages, written, duplicates, quarantined, cursor)

            # The loop exits through complete(), never by advancing the cursor early.
        finally:
            self.repository.release_lease(tenant_id, owner)

    @staticmethod
    def _validate_invoice(invoice: Any) -> dict[str, Any]:
        if not isinstance(invoice, dict):
            raise ValidationError("Invoice must be an object")
        invoice_id = invoice.get("InvoiceID")
        if not isinstance(invoice_id, str) or not invoice_id.strip():
            raise ValidationError("InvoiceID is required")
        if "UpdatedDateUTC" in invoice and not isinstance(invoice["UpdatedDateUTC"], str):
            raise ValidationError("UpdatedDateUTC must be a string")
        return copy.deepcopy(invoice)

    @staticmethod
    def _page_count(body: dict[str, Any], previous: int | None) -> int | None:
        pagination = body.get("Pagination")
        if pagination is None:
            return previous
        if not isinstance(pagination, dict):
            raise ValidationError("Pagination must be an object")
        value = pagination.get("pageCount")
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValidationError("Pagination.pageCount must be a non-negative integer")
        if previous is not None and value != previous:
            raise ValidationError("Pagination.pageCount changed during the sync window")
        return value
