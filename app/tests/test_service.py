"""Business-layer tests: validation, stock reservation, idempotency and races.

Run from the repository root:
    python3 -m unittest app.tests.test_service -v
"""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pdp.errors import (  # noqa: E402
    IdempotencyConflictError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)
from pdp.service import PdpService  # noqa: E402

PRODUCT_ID = "aeris-tee-001"


class TestCatalogue(unittest.TestCase):
    def setUp(self) -> None:
        self.service = PdpService()

    def test_seed_product_has_two_dimensions_and_eleven_skus(self) -> None:
        product = self.service.get_product(PRODUCT_ID)
        self.assertEqual([option["id"] for option in product["options"]], ["colour", "size"])
        self.assertEqual(len(product["skus"]), 11)

    def test_impossible_combination_has_no_sku(self) -> None:
        product = self.service.get_product(PRODUCT_ID)
        combinations = {
            (sku["optionValues"]["colour"], sku["optionValues"]["size"])
            for sku in product["skus"]
        }
        self.assertNotIn(("sage", "l"), combinations)

    def test_out_of_stock_sku_is_exposed_with_zero_quantity(self) -> None:
        product = self.service.get_product(PRODUCT_ID)
        graphite_l = next(sku for sku in product["skus"] if sku["id"] == "graphite-l")
        self.assertEqual(graphite_l["availableQuantity"], 0)

    def test_unknown_product_raises_not_found(self) -> None:
        with self.assertRaises(NotFoundError) as caught:
            self.service.get_product("missing")
        self.assertEqual(caught.exception.code, "E_PRODUCT_NOT_FOUND")


class TestAddToCart(unittest.TestCase):
    def setUp(self) -> None:
        self.service = PdpService()

    def add(self, sku_id: str = "graphite-xs", quantity: int = 1, key: str = "key-1"):
        return self.service.add_to_cart(
            sku_id=sku_id, quantity=quantity, idempotency_key=key
        )

    def test_success_decrements_stock_and_updates_cart(self) -> None:
        result = self.add(quantity=2)
        self.assertFalse(result.replayed)
        self.assertEqual(result.response["remainingStock"], 2)
        self.assertEqual(result.response["quantityAdded"], 2)
        self.assertEqual(result.response["item"]["lineTotalMinor"], 7800)
        cart = self.service.get_cart()
        self.assertEqual(cart["totalItemCount"], 2)
        self.assertEqual(cart["subtotalMinor"], 7800)
        product = self.service.get_product(PRODUCT_ID)
        self.assertEqual(
            next(sku for sku in product["skus"] if sku["id"] == "graphite-xs")[
                "availableQuantity"
            ],
            2,
        )

    def test_repeated_key_and_body_is_a_pure_replay(self) -> None:
        first = self.add(quantity=2)
        replay = self.add(quantity=2)
        self.assertTrue(replay.replayed)
        self.assertEqual(replay.response, first.response)
        self.assertEqual(self.service.get_cart()["totalItemCount"], 2)

    def test_same_key_with_different_body_is_conflict(self) -> None:
        self.add(quantity=1)
        with self.assertRaises(IdempotencyConflictError):
            self.add(quantity=2)
        self.assertEqual(self.service.get_cart()["totalItemCount"], 1)

    def test_unknown_sku_is_rejected(self) -> None:
        with self.assertRaises(NotFoundError) as caught:
            self.add(sku_id="sage-l")
        self.assertEqual(caught.exception.code, "E_SKU_NOT_FOUND")

    def test_insufficient_stock_is_rejected(self) -> None:
        with self.assertRaises(InsufficientStockError) as caught:
            self.add(sku_id="sand-m", quantity=2)
        self.assertEqual(caught.exception.details["available"], 1)
        self.assertEqual(self.service.get_cart()["totalItemCount"], 0)

    def test_out_of_stock_sku_cannot_be_added(self) -> None:
        with self.assertRaises(InsufficientStockError):
            self.add(sku_id="graphite-l", quantity=1)

    def test_quantity_boundaries_and_types(self) -> None:
        for bad in (0, 100, True, 1.5, "2", None):
            with self.subTest(quantity=bad):
                with self.assertRaises(ValidationError):
                    self.add(quantity=bad)
        self.assertEqual(self.service.get_cart()["totalItemCount"], 0)

    def test_idempotency_key_validation(self) -> None:
        for bad in ("", "   ", 123, "x" * 129):
            with self.subTest(key=bad):
                with self.assertRaises(ValidationError):
                    self.add(key=bad)

    def test_sku_id_validation(self) -> None:
        for bad in ("", None, 7):
            with self.subTest(sku_id=bad):
                with self.assertRaises(ValidationError):
                    self.add(sku_id=bad)

    def test_different_keys_accumulate_cart_quantity(self) -> None:
        self.add(key="k1")
        self.add(key="k2")
        self.assertEqual(self.service.get_cart()["totalItemCount"], 2)


class TestClearCart(unittest.TestCase):
    def setUp(self) -> None:
        self.service = PdpService()

    @staticmethod
    def stock_by_id(service: PdpService) -> dict[str, int]:
        return {
            sku["id"]: sku["availableQuantity"]
            for sku in service.get_product(PRODUCT_ID)["skus"]
        }

    def test_clear_restores_every_reserved_unit_and_empties_cart(self) -> None:
        self.service.add_to_cart(sku_id="graphite-xs", quantity=2, idempotency_key="k1")
        self.service.add_to_cart(sku_id="sand-m", quantity=1, idempotency_key="k2")
        before = self.stock_by_id(self.service)

        result = self.service.clear_cart()

        self.assertEqual(result["restoredItemCount"], 3)
        self.assertEqual(result["cart"]["items"], [])
        after = self.stock_by_id(self.service)
        self.assertEqual(after["graphite-xs"], before["graphite-xs"] + 2)
        self.assertEqual(after["sand-m"], before["sand-m"] + 1)
        self.assertEqual(self.service.get_cart()["totalItemCount"], 0)

    def test_repeated_clear_is_a_noop(self) -> None:
        self.service.add_to_cart(sku_id="graphite-xs", quantity=1, idempotency_key="k1")
        self.service.clear_cart()
        stock_after_first = self.stock_by_id(self.service)

        second = self.service.clear_cart()

        self.assertEqual(second["restoredItemCount"], 0)
        self.assertEqual(self.stock_by_id(self.service), stock_after_first)

    def test_old_idempotency_key_can_not_restore_the_cart_after_clear(self) -> None:
        self.service.add_to_cart(sku_id="graphite-xs", quantity=2, idempotency_key="k1")
        self.service.clear_cart()
        stock_after_clear = self.stock_by_id(self.service)

        replay = self.service.add_to_cart(
            sku_id="graphite-xs", quantity=2, idempotency_key="k1"
        )

        self.assertTrue(replay.replayed)
        self.assertEqual(self.service.get_cart()["items"], [])
        self.assertEqual(self.stock_by_id(self.service), stock_after_clear)

    def test_stock_can_be_reserved_again_after_clear(self) -> None:
        self.service.add_to_cart(sku_id="sand-m", quantity=1, idempotency_key="k1")
        self.assertEqual(self.stock_by_id(self.service)["sand-m"], 0)

        self.service.clear_cart()

        result = self.service.add_to_cart(
            sku_id="sand-m", quantity=1, idempotency_key="k2"
        )
        self.assertFalse(result.replayed)
        self.assertEqual(self.stock_by_id(self.service)["sand-m"], 0)

    def test_clear_and_add_are_serialized(self) -> None:
        original_stock = self.stock_by_id(self.service)["graphite-xs"]
        self.service.add_to_cart(sku_id="graphite-xs", quantity=2, idempotency_key="before")
        barrier = threading.Barrier(2)
        errors: list[str] = []
        errors_lock = threading.Lock()

        def clear_worker() -> None:
            barrier.wait(timeout=5)
            self.service.clear_cart()

        def add_worker() -> None:
            barrier.wait(timeout=5)
            try:
                self.service.add_to_cart(
                    sku_id="graphite-xs", quantity=1, idempotency_key="during"
                )
            except Exception as error:  # pragma: no cover - assertion reports below
                with errors_lock:
                    errors.append(type(error).__name__)

        threads = [
            threading.Thread(target=clear_worker),
            threading.Thread(target=add_worker),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        cart_quantity = self.service.get_cart()["totalItemCount"]
        remaining = self.stock_by_id(self.service)["graphite-xs"]
        self.assertEqual(remaining + cart_quantity, original_stock)


class TestStockRace(unittest.TestCase):
    def test_concurrent_requests_cannot_reserve_the_same_final_unit(self) -> None:
        service = PdpService()
        attempts = 20
        barrier = threading.Barrier(attempts)
        successes: list[int] = []
        failures: list[str] = []
        lock = threading.Lock()

        def worker(index: int) -> None:
            barrier.wait(timeout=5)
            try:
                service.add_to_cart(
                    sku_id="sand-m", quantity=1, idempotency_key=f"race-{index}"
                )
                with lock:
                    successes.append(index)
            except InsufficientStockError:
                with lock:
                    failures.append("stock")
            except Exception as error:  # pragma: no cover - assertion reports below
                with lock:
                    failures.append(type(error).__name__)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(attempts)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(len(successes), 1, "exactly one request may reserve the final unit")
        self.assertEqual(len(failures), attempts - 1)
        remaining = next(
            sku["availableQuantity"]
            for sku in service.get_product(PRODUCT_ID)["skus"]
            if sku["id"] == "sand-m"
        )
        self.assertEqual(remaining, 0)
        self.assertEqual(service.get_cart()["totalItemCount"], 1)


if __name__ == "__main__":
    unittest.main()
