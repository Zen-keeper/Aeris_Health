"""Domain models for the product detail page.

Money is represented as integer minor units (cents) everywhere on the server;
the client formats it for display. This avoids floating-point rounding errors
and makes the API contract unambiguous.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import ValidationError

MAX_QUANTITY = 99
MAX_IDEMPOTENCY_KEY_LENGTH = 128


@dataclass(frozen=True)
class OptionValue:
    value: str
    label: str

    def to_dict(self) -> dict[str, str]:
        return {"value": self.value, "label": self.label}


@dataclass(frozen=True)
class OptionDimension:
    id: str
    name: str
    values: tuple[OptionValue, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "values": [value.to_dict() for value in self.values],
        }


@dataclass(frozen=True)
class Sku:
    """A purchasable combination of all option dimensions."""

    id: str
    sku: str
    name: str
    option_values: Mapping[str, str]
    price_minor: int
    available_quantity: int
    image: str

    def to_dict(self, *, available_quantity: int | None = None) -> dict[str, Any]:
        return {
            "id": self.id,
            "sku": self.sku,
            "name": self.name,
            "optionValues": dict(self.option_values),
            "priceMinor": self.price_minor,
            "availableQuantity": (
                self.available_quantity if available_quantity is None else available_quantity
            ),
            "image": self.image,
        }


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    description: str
    currency: str
    options: tuple[OptionDimension, ...]
    skus: tuple[Sku, ...]

    def to_dict(self, *, stock_by_sku: Mapping[str, int] | None = None) -> dict[str, Any]:
        stock = stock_by_sku or {}
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "currency": self.currency,
            "options": [option.to_dict() for option in self.options],
            "skus": [
                item.to_dict(available_quantity=stock.get(item.id, item.available_quantity))
                for item in self.skus
            ],
        }


@dataclass(frozen=True)
class CartItem:
    sku_id: str
    quantity: int
    unit_price_minor: int
    name: str
    image: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "skuId": self.sku_id,
            "quantity": self.quantity,
            "unitPriceMinor": self.unit_price_minor,
            "lineTotalMinor": self.unit_price_minor * self.quantity,
            "name": self.name,
            "image": self.image,
        }


@dataclass(frozen=True)
class CartView:
    items: tuple[CartItem, ...] = field(default_factory=tuple)

    @property
    def total_item_count(self) -> int:
        return sum(item.quantity for item in self.items)

    @property
    def subtotal_minor(self) -> int:
        return sum(item.unit_price_minor * item.quantity for item in self.items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "totalItemCount": self.total_item_count,
            "subtotalMinor": self.subtotal_minor,
        }


def validate_quantity(value: Any) -> int:
    """Reject booleans, non-integers and out-of-range quantities."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError("quantity must be an integer")
    if not 1 <= value <= MAX_QUANTITY:
        raise ValidationError(f"quantity must be between 1 and {MAX_QUANTITY}")
    return value


def validate_idempotency_key(value: Any) -> str:
    """Idempotency-Key is required and bounded; no format assumptions are made."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError("Idempotency-Key header is required")
    if len(value) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValidationError(
            f"Idempotency-Key must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} characters"
        )
    return value
