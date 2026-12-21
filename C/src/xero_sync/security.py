"""C6 allow-listed observability and atomic refresh-token rotation."""

from __future__ import annotations

import copy
import re
import threading
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable, Mapping

from .errors import StaleTokenWrite, ValidationError


_PEM = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
    re.DOTALL,
)
_BEARER = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_SENSITIVE_QUERY = re.compile(
    r"(?i)([?&](?:access_token|refresh_token|client_secret|code|signature)=)[^&\s]+"
)


def redact_text(value: str) -> str:
    value = _PEM.sub("[REDACTED_PRIVATE_KEY]", value)
    value = _BEARER.sub(lambda match: f"{match.group(1)} [REDACTED]", value)
    value = _JWT.sub("[REDACTED_JWT]", value)
    return _SENSITIVE_QUERY.sub(lambda match: f"{match.group(1)}[REDACTED]", value)


# Only these fields may enter application logs. Everything else is dropped rather
# than relying on a best-effort denylist for arbitrary invoice/customer objects.
SAFE_LOG_FIELDS = frozenset(
    {
        "run_id",
        "tenant_id",
        "connection_id",
        "invoice_id",
        "order_id",
        "page",
        "status",
        "latency_ms",
        "retry_count",
        "retry_after",
        "error_category",
        "rate_limit_problem",
        "min_limit_remaining",
        "day_limit_remaining",
        "app_min_limit_remaining",
        "cursor_lag_seconds",
        "correlation_id",
    }
)


class SafeLogger:
    """In-memory structured logger used by the reference implementation and tests."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.dropped_fields = 0
        self._lock = threading.Lock()

    @staticmethod
    def correlation_id() -> str:
        return uuid.uuid4().hex

    def log(self, event: str, *, correlation_id: str, **fields: Any) -> dict[str, Any]:
        if not event or not correlation_id:
            raise ValidationError("event and correlation_id are required")
        record: dict[str, Any] = {
            "event": redact_text(event),
            "correlation_id": redact_text(correlation_id),
        }
        dropped = 0
        for key, value in fields.items():
            if key not in SAFE_LOG_FIELDS:
                dropped += 1
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                record[key] = redact_text(str(value)) if isinstance(value, str) else value
            else:
                # Structured payloads are intentionally not logged by this allowlist.
                dropped += 1
        if dropped:
            record["dropped_fields"] = dropped
        with self._lock:
            self.records.append(record)
            self.dropped_fields += dropped
        return copy.deepcopy(record)


class Observability:
    def __init__(
        self,
        *,
        alert_thresholds: Mapping[int, int] | None = None,
        sync_lag_sla_seconds: int = 900,
    ) -> None:
        self.logger = SafeLogger()
        self.thresholds = dict(alert_thresholds or {401: 3, 403: 1, 429: 5})
        self.sync_lag_sla_seconds = sync_lag_sla_seconds
        self.counters: dict[str, int] = {}
        self.gauges: dict[str, float] = {}
        self.alerts: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def _increment(self, name: str) -> int:
        with self._lock:
            self.counters[name] = self.counters.get(name, 0) + 1
            return self.counters[name]

    def record_api_status(self, tenant_id: str, status: int, correlation_id: str) -> None:
        count = self._increment(f"http.{status}")
        self.logger.log(
            "xero.api.response",
            correlation_id=correlation_id,
            tenant_id=tenant_id,
            status=status,
        )
        threshold = self.thresholds.get(status)
        if threshold is not None and count >= threshold:
            with self._lock:
                self.alerts.append(
                    {"kind": "http_status_threshold", "tenant_id": tenant_id, "status": status, "count": count}
                )

    def record_sync_lag(self, tenant_id: str, lag_seconds: float, correlation_id: str) -> None:
        if lag_seconds < 0:
            raise ValidationError("lag_seconds must be non-negative")
        with self._lock:
            self.gauges[f"sync_lag.{tenant_id}"] = lag_seconds
            if lag_seconds > self.sync_lag_sla_seconds:
                self.alerts.append(
                    {"kind": "sync_lag", "tenant_id": tenant_id, "lag_seconds": lag_seconds}
                )
        self.logger.log(
            "xero.sync.lag",
            correlation_id=correlation_id,
            tenant_id=tenant_id,
            cursor_lag_seconds=lag_seconds,
        )

    def record_retry_exhaustion(self, tenant_id: str, correlation_id: str) -> None:
        count = self._increment("retry_budget_exhausted")
        with self._lock:
            self.alerts.append(
                {"kind": "retry_budget_exhausted", "tenant_id": tenant_id, "count": count}
            )
        self.logger.log(
            "xero.retry.exhausted",
            correlation_id=correlation_id,
            tenant_id=tenant_id,
            error_category="retry_budget_exhausted",
        )


@dataclass(frozen=True)
class TokenRecord:
    xero_user_id: str
    access_token: str
    refresh_token: str
    version: int
    updated_at: datetime


class RotatingTokenStore:
    """Per-user refresh serialisation and compare-and-swap token persistence."""

    def __init__(self) -> None:
        self._records: dict[str, TokenRecord] = {}
        self._locks: dict[str, threading.RLock] = {}
        self._lock = threading.Lock()

    def _user_lock(self, user_id: str) -> threading.RLock:
        # refresh_serialized() holds this lock while calling compare_and_swap(),
        # which re-enters it. A plain Lock would deadlock, so this must be reentrant.
        with self._lock:
            return self._locks.setdefault(user_id, threading.RLock())

    def save_initial(
        self,
        user_id: str,
        access_token: str,
        refresh_token: str,
        now: datetime,
    ) -> TokenRecord:
        self._validate(user_id, access_token, refresh_token)
        with self._user_lock(user_id):
            with self._lock:
                if user_id in self._records:
                    raise ValidationError("Initial token already exists; use compare_and_swap")
                record = TokenRecord(user_id, access_token, refresh_token, 1, now)
                self._records[user_id] = record
                return record

    def get(self, user_id: str) -> TokenRecord:
        with self._lock:
            return copy.deepcopy(self._records[user_id])

    def compare_and_swap(
        self,
        user_id: str,
        expected_version: int,
        access_token: str,
        refresh_token: str,
        now: datetime,
    ) -> TokenRecord:
        self._validate(user_id, access_token, refresh_token)
        with self._user_lock(user_id):
            with self._lock:
                current = self._records[user_id]
                if current.version != expected_version:
                    raise StaleTokenWrite("Refresh token version is stale")
                updated = replace(
                    current,
                    access_token=access_token,
                    refresh_token=refresh_token,
                    version=current.version + 1,
                    updated_at=now,
                )
                self._records[user_id] = updated
                return updated

    def refresh_serialized(
        self,
        user_id: str,
        callback: Callable[[TokenRecord], tuple[str, str]],
        now: datetime,
    ) -> TokenRecord:
        """Run the remote refresh while holding only this Xero user's lock."""

        with self._user_lock(user_id):
            current = self.get(user_id)
            new_access, new_refresh = callback(copy.deepcopy(current))
            return self.compare_and_swap(
                user_id,
                current.version,
                new_access,
                new_refresh,
                now,
            )

    def metadata(self, user_id: str) -> dict[str, Any]:
        record = self.get(user_id)
        return {
            "xero_user_id": record.xero_user_id,
            "version": record.version,
            "updated_at": record.updated_at,
        }

    @staticmethod
    def _validate(user_id: str, access_token: str, refresh_token: str) -> None:
        if not user_id or not access_token or not refresh_token:
            raise ValidationError("user_id, access_token and refresh_token are required")
