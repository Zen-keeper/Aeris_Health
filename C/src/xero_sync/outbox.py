"""C5 outbox, idempotent invoice creation and conservative reconciliation."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping

from .errors import (
    APIError,
    DuplicateOperation,
    ReconciliationConflict,
    ValidationError,
)
from .http import INVOICES_PATH, XeroAPI

UTC = timezone.utc
IDEMPOTENCY_TTL = timedelta(minutes=6)


def new_idempotency_key() -> str:
    """Four hyphen-less UUIDs produce exactly Xero's maximum 128 characters."""

    return "".join(uuid.uuid4().hex for _ in range(4))


def request_fingerprint(tenant_id: str, payload: Mapping[str, Any]) -> str:
    try:
        canonical = json.dumps(
            {
                "method": "POST",
                "url": INVOICES_PATH,
                "tenant_id": tenant_id,
                "body": payload,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
    except (TypeError, ValueError) as error:
        raise ValidationError("Invoice payload must be JSON serialisable") from error
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class OutboxRecord:
    tenant_id: str
    order_id: str
    operation: str
    payload: dict[str, Any]
    fingerprint: str
    idempotency_key: str
    state: str = "PENDING"
    invoice_id: str | None = None
    attempts: int = 0
    first_sent_at: datetime | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    last_error: str | None = None


@dataclass(frozen=True)
class CreateResult:
    status: str
    order_id: str
    invoice_id: str | None
    idempotency_key: str
    attempts: int


class MemoryOutboxStore:
    """Atomic unique outbox records and expiring worker leases."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str], OutboxRecord] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _key(tenant_id: str, order_id: str, operation: str) -> tuple[str, str, str]:
        return tenant_id, order_id, operation

    def create_or_get(
        self,
        tenant_id: str,
        order_id: str,
        operation: str,
        payload: Mapping[str, Any],
        key_factory: Callable[[], str],
    ) -> OutboxRecord:
        fingerprint = request_fingerprint(tenant_id, payload)
        key = self._key(tenant_id, order_id, operation)
        with self._lock:
            existing = self._records.get(key)
            if existing:
                if existing.fingerprint != fingerprint:
                    raise DuplicateOperation("The same order operation has a different request body")
                return existing
            idempotency_key = key_factory()
            if len(idempotency_key) > 128 or not idempotency_key:
                raise ValidationError("Idempotency key length must be 1..128")
            record = OutboxRecord(
                tenant_id=tenant_id,
                order_id=order_id,
                operation=operation,
                payload=copy.deepcopy(dict(payload)),
                fingerprint=fingerprint,
                idempotency_key=idempotency_key,
            )
            self._records[key] = record
            return record

    def get(self, tenant_id: str, order_id: str, operation: str = "CREATE_INVOICE") -> OutboxRecord:
        with self._lock:
            return copy.deepcopy(self._records[self._key(tenant_id, order_id, operation)])

    def claim(
        self,
        tenant_id: str,
        order_id: str,
        operation: str,
        owner: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool:
        if lease_seconds <= 0:
            raise ValidationError("Outbox lease must be positive")
        key = self._key(tenant_id, order_id, operation)
        with self._lock:
            record = self._records[key]
            if record.state in {"SYNCED", "FAILED", "RECONCILIATION_REQUIRED"}:
                return False
            if (
                record.lease_expires_at is not None
                and record.lease_expires_at > now
                and record.lease_owner != owner
            ):
                return False
            self._records[key] = replace(
                record,
                lease_owner=owner,
                lease_expires_at=now + timedelta(seconds=lease_seconds),
            )
            return True

    def _owned(self, key: tuple[str, str, str], owner: str) -> OutboxRecord:
        record = self._records[key]
        if record.lease_owner != owner:
            raise ValidationError("Worker does not own the outbox lease")
        return record

    def mark_sending(self, record: OutboxRecord, owner: str, now: datetime) -> OutboxRecord:
        key = self._key(record.tenant_id, record.order_id, record.operation)
        with self._lock:
            current = self._owned(key, owner)
            updated = replace(
                current,
                state="SENDING",
                attempts=current.attempts + 1,
                first_sent_at=current.first_sent_at or now,
                last_error=None,
            )
            self._records[key] = updated
            return updated

    def mark_unknown(self, record: OutboxRecord, owner: str, reason: str) -> None:
        key = self._key(record.tenant_id, record.order_id, record.operation)
        with self._lock:
            current = self._owned(key, owner)
            self._records[key] = replace(
                current,
                state="UNKNOWN",
                lease_owner=None,
                lease_expires_at=None,
                last_error=reason,
            )

    def mark_synced(self, record: OutboxRecord, owner: str, invoice_id: str) -> None:
        if not invoice_id:
            raise ValidationError("invoice_id is required")
        key = self._key(record.tenant_id, record.order_id, record.operation)
        with self._lock:
            current = self._owned(key, owner)
            self._records[key] = replace(
                current,
                state="SYNCED",
                invoice_id=invoice_id,
                lease_owner=None,
                lease_expires_at=None,
                last_error=None,
            )

    def mark_failed(self, record: OutboxRecord, owner: str, reason: str) -> None:
        key = self._key(record.tenant_id, record.order_id, record.operation)
        with self._lock:
            current = self._owned(key, owner)
            self._records[key] = replace(
                current,
                state="FAILED",
                lease_owner=None,
                lease_expires_at=None,
                last_error=reason,
            )

    def require_reconciliation(self, record: OutboxRecord, owner: str, reason: str) -> None:
        key = self._key(record.tenant_id, record.order_id, record.operation)
        with self._lock:
            current = self._owned(key, owner)
            self._records[key] = replace(
                current,
                state="RECONCILIATION_REQUIRED",
                lease_owner=None,
                lease_expires_at=None,
                last_error=reason,
            )

    def replace_key(self, record: OutboxRecord, owner: str, key_factory: Callable[[], str]) -> OutboxRecord:
        key = self._key(record.tenant_id, record.order_id, record.operation)
        with self._lock:
            current = self._owned(key, owner)
            new_key = key_factory()
            if not new_key or len(new_key) > 128:
                raise ValidationError("Idempotency key length must be 1..128")
            if new_key == current.idempotency_key:
                raise ValidationError("A new send attempt requires a new idempotency key")
            updated = replace(current, idempotency_key=new_key, first_sent_at=None)
            self._records[key] = updated
            return updated


class InvoiceCreator:
    def __init__(
        self,
        api: XeroAPI,
        store: MemoryOutboxStore,
        *,
        key_factory: Callable[[], str] = new_idempotency_key,
        lease_seconds: int = 60,
    ) -> None:
        self.api = api
        self.store = store
        self.key_factory = key_factory
        self.lease_seconds = lease_seconds

    def process(
        self,
        access_token: str,
        tenant_id: str,
        order_id: str,
        payload: Mapping[str, Any],
        now: datetime,
        operation: str = "CREATE_INVOICE",
    ) -> CreateResult:
        self._validate_payload(order_id, payload)
        record = self.store.create_or_get(
            tenant_id, order_id, operation, payload, self.key_factory
        )
        if record.state == "SYNCED":
            return CreateResult("SYNCED", order_id, record.invoice_id, record.idempotency_key, record.attempts)
        if record.state in {"FAILED", "RECONCILIATION_REQUIRED"}:
            return CreateResult(record.state, order_id, record.invoice_id, record.idempotency_key, record.attempts)

        owner = uuid.uuid4().hex
        if not self.store.claim(tenant_id, order_id, operation, owner, now, self.lease_seconds):
            latest = self.store.get(tenant_id, order_id, operation)
            status = "SYNCED" if latest.state == "SYNCED" else "IN_PROGRESS"
            return CreateResult(status, order_id, latest.invoice_id, latest.idempotency_key, latest.attempts)

        try:
            record = self.store.get(tenant_id, order_id, operation)
            if (
                record.first_sent_at is not None
                and now - record.first_sent_at >= IDEMPOTENCY_TTL
            ):
                try:
                    reconciled = self._reconcile_or_rotate_key(access_token, record, owner)
                except (TimeoutError, OSError) as error:
                    self.store.mark_unknown(record, owner, type(error).__name__)
                    return CreateResult(
                        "UNKNOWN", order_id, None, record.idempotency_key, record.attempts
                    )
                except APIError as error:
                    self.store.mark_unknown(record, owner, f"HTTP {error.status}")
                    raise
                if reconciled is not None:
                    return reconciled
                record = self.store.get(tenant_id, order_id, operation)

            record = self.store.mark_sending(record, owner, now)
            try:
                invoice = self.api.create_invoice(
                    access_token,
                    tenant_id,
                    record.payload,
                    record.idempotency_key,
                )
            except (TimeoutError, OSError) as error:
                self.store.mark_unknown(record, owner, type(error).__name__)
                return CreateResult(
                    "UNKNOWN", order_id, None, record.idempotency_key, record.attempts
                )
            except APIError as error:
                if 400 <= error.status < 500 and error.status != 429:
                    self.store.mark_failed(record, owner, f"HTTP {error.status}")
                else:
                    self.store.mark_unknown(record, owner, f"HTTP {error.status}")
                raise

            try:
                self.store.mark_synced(record, owner, invoice["InvoiceID"])
            except Exception:
                # The remote create succeeded. Preserve UNKNOWN so a later worker
                # replays the same key instead of issuing a new invoice.
                self.store.mark_unknown(record, owner, "local commit failed after remote success")
                return CreateResult(
                    "UNKNOWN", order_id, invoice["InvoiceID"], record.idempotency_key, record.attempts
                )
            return CreateResult(
                "SYNCED", order_id, invoice["InvoiceID"], record.idempotency_key, record.attempts
            )
        except Exception:
            # Validation/reconciliation failures use explicit terminal states. Other
            # unexpected exceptions leave the lease to expire for crash recovery.
            raise

    def _reconcile_or_rotate_key(
        self,
        access_token: str,
        record: OutboxRecord,
        owner: str,
    ) -> CreateResult | None:
        candidates = self.api.search_invoices(
            access_token, record.tenant_id, record.order_id
        )
        same_reference = [
            item for item in candidates if item.get("Reference") == record.order_id
        ]
        if not same_reference:
            self.store.replace_key(record, owner, self.key_factory)
            return None

        exact = [item for item in same_reference if self._exact_match(item, record.payload)]
        if len(same_reference) != 1 or len(exact) != 1:
            reason = "Ambiguous or mismatched invoice reconciliation candidates"
            self.store.require_reconciliation(record, owner, reason)
            raise ReconciliationConflict(reason)
        invoice_id = exact[0].get("InvoiceID")
        if not isinstance(invoice_id, str) or not invoice_id:
            reason = "Reconciliation candidate has no InvoiceID"
            self.store.require_reconciliation(record, owner, reason)
            raise ReconciliationConflict(reason)
        self.store.mark_synced(record, owner, invoice_id)
        return CreateResult(
            "SYNCED",
            record.order_id,
            invoice_id,
            record.idempotency_key,
            record.attempts,
        )

    @staticmethod
    def _exact_match(candidate: Mapping[str, Any], payload: Mapping[str, Any]) -> bool:
        try:
            amount_equal = Decimal(str(candidate.get("Total"))) == Decimal(str(payload.get("Total")))
        except (InvalidOperation, ValueError):
            amount_equal = False
        candidate_contact = candidate.get("Contact")
        payload_contact = payload.get("Contact")
        contact_equal = (
            isinstance(candidate_contact, Mapping)
            and isinstance(payload_contact, Mapping)
            and candidate_contact.get("ContactID") == payload_contact.get("ContactID")
        )
        return bool(
            amount_equal
            and contact_equal
            and candidate.get("CurrencyCode") == payload.get("CurrencyCode")
        )

    @staticmethod
    def _validate_payload(order_id: str, payload: Mapping[str, Any]) -> None:
        if not order_id or not isinstance(payload, Mapping):
            raise ValidationError("order_id and invoice payload are required")
        if payload.get("Reference") != order_id:
            raise ValidationError("Invoice Reference must equal the internal order_id")
        if not payload.get("CurrencyCode"):
            raise ValidationError("CurrencyCode is required for reconciliation")
        contact = payload.get("Contact")
        if not isinstance(contact, Mapping) or not contact.get("ContactID"):
            raise ValidationError("Contact.ContactID is required for reconciliation")
        try:
            amount = Decimal(str(payload.get("Total")))
        except (InvalidOperation, ValueError) as error:
            raise ValidationError("Total must be a valid decimal amount") from error
        if not amount.is_finite():
            raise ValidationError("Total must be a finite decimal amount")
