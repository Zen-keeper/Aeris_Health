"""Business layer: product reads, stock-aware cart writes and idempotency.

Concurrency decision: a single re-entrant lock guards all mutable state. Stock
checks and decrements happen inside that lock, so two concurrent requests can
never both observe the final unit as available. This is correct for a single
process with in-memory storage; a multi-process deployment must replace the
lock with an atomic conditional UPDATE in a database (see app/README.md).
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from dataclasses import dataclass
from typing import Any, Mapping

from .catalog import build_seed_product
from .errors import (
    IdempotencyConflictError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from .models import (
    CartItem,
    CartView,
    Product,
    Sku,
    validate_idempotency_key,
    validate_quantity,
)


@dataclass(frozen=True)
class _IdempotencyEntry:
    fingerprint: str
    response: dict[str, Any]


@dataclass(frozen=True)
class AddResult:
    response: dict[str, Any]
    replayed: bool


def _request_fingerprint(sku_id: str, quantity: int) -> str:
    canonical = json.dumps(
        {"skuId": sku_id, "quantity": quantity},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PdpService:
    """Thread-safe in-memory service with seeded data."""

    def __init__(self, product: Product | None = None) -> None:
        self._product = product or build_seed_product()
        self._sku_by_id: dict[str, Sku] = {sku.id: sku for sku in self._product.skus}
        # Stock is mutable and kept separately from the immutable catalogue SKU.
        self._stock: dict[str, int] = {
            sku.id: sku.available_quantity for sku in self._product.skus
        }
        self._cart: dict[str, CartItem] = {}
        self._idempotency: dict[str, _IdempotencyEntry] = {}
        self._lock = threading.RLock()

    def get_product(self, product_id: str) -> dict[str, Any]:
        """Return the product with the *current* stock, never a cached snapshot."""
        with self._lock:
            if product_id != self._product.id:
                raise NotFoundError(
                    f"Product '{product_id}' does not exist", code="E_PRODUCT_NOT_FOUND"
                )
            return self._product.to_dict(stock_by_sku=self._stock)

    def get_cart(self) -> dict[str, Any]:
        with self._lock:
            view = CartView(tuple(self._cart.values()))
            return view.to_dict()

    def clear_cart(self) -> dict[str, Any]:
        """Empty the cart and return every reserved unit to stock.

        The restore and the clear share one critical section with add_to_cart,
        so a concurrent add can never observe a half-restored stock value.
        Idempotency entries are intentionally kept: replaying an old add key
        after a clear must not re-reserve stock or resurrect a cart line.
        """
        with self._lock:
            restored = sum(item.quantity for item in self._cart.values())
            for item in self._cart.values():
                self._stock[item.sku_id] += item.quantity
            self._cart.clear()
            return {
                "cart": CartView(()).to_dict(),
                "restoredItemCount": restored,
            }

    def add_to_cart(
        self,
        *,
        sku_id: Any,
        quantity: Any,
        idempotency_key: Any,
    ) -> AddResult:
        """Validate, reserve stock and update the cart atomically.

        A repeated (key, request) pair returns the original response without
        touching stock again. Reusing a key with a different body is a conflict
        rather than a silent no-op, so clients detect programming mistakes.
        """
        # Input validation fails before any state is read.
        if not isinstance(sku_id, str) or not sku_id:
            raise ValidationError("skuId must be a non-empty string")
        checked_quantity = validate_quantity(quantity)
        checked_key = validate_idempotency_key(idempotency_key)
        fingerprint = _request_fingerprint(sku_id, checked_quantity)

        with self._lock:
            cached = self._idempotency.get(checked_key)
            if cached is not None:
                if cached.fingerprint != fingerprint:
                    raise IdempotencyConflictError(checked_key)
                return AddResult(copy.deepcopy(cached.response), replayed=True)

            sku = self._sku_by_id.get(sku_id)
            if sku is None:
                raise NotFoundError(
                    f"SKU '{sku_id}' does not exist", code="E_SKU_NOT_FOUND"
                )

            available = self._stock[sku.id]
            if available < checked_quantity:
                raise InsufficientStockError(checked_quantity, available, sku.id)

            # The check and the decrement are one critical section: no oversell.
            self._stock[sku.id] = available - checked_quantity
            existing = self._cart.get(sku.id)
            self._cart[sku.id] = CartItem(
                sku_id=sku.id,
                quantity=(existing.quantity if existing else 0) + checked_quantity,
                unit_price_minor=sku.price_minor,
                name=sku.name,
                image=sku.image,
            )

            response = self._build_add_response(sku.id, checked_quantity)
            self._idempotency[checked_key] = _IdempotencyEntry(fingerprint, response)
            return AddResult(copy.deepcopy(response), replayed=False)

    def _build_add_response(self, sku_id: str, quantity: int) -> dict[str, Any]:
        item = self._cart[sku_id]
        cart = CartView(tuple(self._cart.values()))
        return {
            "item": item.to_dict(),
            "cart": cart.to_dict(),
            "remainingStock": self._stock[sku_id],
            "quantityAdded": quantity,
        }
