"""C4 retry decisions, per-tenant scheduling and concurrency guards."""

from __future__ import annotations

import random
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Iterator

from .diagnostics import DiagnosticContext, FailureKind, diagnose_api_error
from .errors import APIError, ValidationError
from .http import APIResponse

UTC = timezone.utc


@dataclass(frozen=True)
class RetryDecision:
    kind: FailureKind
    retryable: bool
    delay_seconds: float
    action: str
    budget_exhausted: bool = False


def parse_retry_after(value: str, now: datetime) -> float | None:
    """Parse delta seconds or HTTP-date; malformed values use normal backoff."""

    if not value:
        return None
    try:
        seconds = int(value)
        return float(max(0, seconds))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(value)
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        return max(0.0, (target - now).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


class RetryPolicy:
    def __init__(
        self,
        *,
        max_attempts: int = 4,
        base_delay: float = 1.0,
        max_delay: float = 60.0,
        jitter: Callable[[float], float] | None = None,
    ) -> None:
        if max_attempts < 1 or base_delay <= 0 or max_delay < base_delay:
            raise ValidationError("Invalid retry budget or delay configuration")
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.jitter = jitter or (lambda upper: random.uniform(0, upper))

    def decide(
        self,
        error: APIError,
        attempt: int,
        now: datetime,
        context: DiagnosticContext | None = None,
    ) -> RetryDecision:
        if attempt < 1:
            raise ValidationError("attempt is one-based and must be >= 1")
        diagnostic = diagnose_api_error(error, context or DiagnosticContext())
        if not diagnostic.retryable:
            return RetryDecision(diagnostic.kind, False, 0.0, diagnostic.action)
        if attempt >= self.max_attempts:
            return RetryDecision(
                diagnostic.kind,
                False,
                0.0,
                "retry budget exhausted; defer and alert",
                budget_exhausted=True,
            )

        response = error.response
        exponential = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        server_delay = parse_retry_after(response.header("Retry-After"), now)
        body = str(response.body or "").lower()
        if response.status == 503 and "organisation is offline" in body:
            exponential = max(300.0, exponential)
        delay = server_delay if server_delay is not None else exponential
        # Jitter is additive: a server-directed Retry-After is never shortened.
        jitter = max(0.0, self.jitter(min(1.0, max(0.1, delay * 0.1))))
        return RetryDecision(diagnostic.kind, True, delay + jitter, diagnostic.action)


@dataclass
class _TenantState:
    paused_until: datetime | None = None
    last_decision: RetryDecision | None = None


class RateLimitScheduler:
    """Stores deferral decisions without sleeping a worker thread."""

    def __init__(self, policy: RetryPolicy | None = None) -> None:
        self.policy = policy or RetryPolicy()
        self._states: dict[str, _TenantState] = {}
        self._lock = threading.Lock()

    def observe(self, tenant_id: str, error: APIError, now: datetime, attempt: int = 1) -> RetryDecision:
        decision = self.policy.decide(error, attempt, now)
        if error.status == 429 and decision.retryable:
            problem = error.response.header("X-Rate-Limit-Problem").lower()
            key = "*" if "app" in problem else tenant_id
            paused_until = now.timestamp() + decision.delay_seconds
            with self._lock:
                state = self._states.setdefault(key, _TenantState())
                state.paused_until = datetime.fromtimestamp(paused_until, UTC)
                state.last_decision = decision
        return decision

    def delay_before(self, tenant_id: str, now: datetime) -> float:
        with self._lock:
            candidates = [self._states.get(tenant_id), self._states.get("*")]
            pauses = [state.paused_until for state in candidates if state and state.paused_until]
            if not pauses:
                return 0.0
            return max(0.0, (max(pauses) - now).total_seconds())


class RetryBudget:
    """Thread-safe retry budget shared by workers within one sync run."""

    def __init__(self, limit: int) -> None:
        if limit < 0:
            raise ValidationError("retry budget must be non-negative")
        self.limit = limit
        self._used = 0
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        with self._lock:
            return self.limit - self._used

    def consume(self) -> bool:
        with self._lock:
            if self._used >= self.limit:
                return False
            self._used += 1
            return True


class TenantConcurrencyGate:
    """Bound active requests independently for each tenant."""

    def __init__(self, max_per_tenant: int = 4) -> None:
        if not 1 <= max_per_tenant <= 5:
            raise ValidationError("Xero tenant concurrency must be between 1 and 5")
        self.max_per_tenant = max_per_tenant
        self._semaphores: dict[str, threading.BoundedSemaphore] = {}
        self._active: dict[str, int] = {}
        self._peak: dict[str, int] = {}
        self._lock = threading.Lock()

    def _semaphore(self, tenant_id: str) -> threading.BoundedSemaphore:
        with self._lock:
            return self._semaphores.setdefault(
                tenant_id, threading.BoundedSemaphore(self.max_per_tenant)
            )

    @contextmanager
    def acquire(self, tenant_id: str) -> Iterator[None]:
        semaphore = self._semaphore(tenant_id)
        semaphore.acquire()
        with self._lock:
            self._active[tenant_id] = self._active.get(tenant_id, 0) + 1
            self._peak[tenant_id] = max(
                self._peak.get(tenant_id, 0), self._active[tenant_id]
            )
        try:
            yield
        finally:
            with self._lock:
                self._active[tenant_id] -= 1
            semaphore.release()

    def peak(self, tenant_id: str) -> int:
        with self._lock:
            return self._peak.get(tenant_id, 0)
