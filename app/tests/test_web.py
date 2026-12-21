"""API tests with FastAPI's TestClient: status codes, error envelope, races.

Run from the repository root:
    python3 -m unittest app.tests.test_web -v
"""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fastapi.testclient import TestClient  # noqa: E402

from pdp.service import PdpService  # noqa: E402
from pdp.web import create_app  # noqa: E402

PRODUCT_ID = "aeris-tee-001"


class TestProductApi(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(create_app(PdpService()))

    def test_get_product_returns_options_and_skus(self) -> None:
        response = self.client.get(f"/api/products/{PRODUCT_ID}")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["name"], "Aeris Everyday Tee")
        self.assertEqual(len(body["options"]), 2)
        self.assertEqual(len(body["skus"]), 11)
        self.assertIn("priceMinor", body["skus"][0])

    def test_get_unknown_product_returns_structured_404(self) -> None:
        response = self.client.get("/api/products/missing")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "E_PRODUCT_NOT_FOUND")

    def test_unknown_route_uses_the_same_error_envelope(self) -> None:
        response = self.client.get("/api/unknown")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "E_NOT_FOUND")

    def test_health_endpoint(self) -> None:
        self.assertEqual(self.client.get("/healthz").json(), {"status": "ok"})


class TestCartApi(unittest.TestCase):
    def setUp(self) -> None:
        self.service = PdpService()
        self.client = TestClient(create_app(self.service))

    def add(self, *, sku: str = "graphite-xs", quantity: int = 1, key: str = "key-1"):
        return self.client.post(
            "/api/cart/items",
            json={"skuId": sku, "quantity": quantity},
            headers={"Idempotency-Key": key},
        )

    def test_add_success_returns_201_and_updates_cart(self) -> None:
        response = self.add(quantity=2)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertFalse(body["replayed"])
        self.assertEqual(body["item"]["lineTotalMinor"], 7800)
        self.assertEqual(body["cart"]["totalItemCount"], 2)
        cart = self.client.get("/api/cart").json()
        self.assertEqual(cart["subtotalMinor"], 7800)

    def test_idempotent_replay_returns_200_without_second_reservation(self) -> None:
        first = self.add(quantity=2)
        replay = self.add(quantity=2)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(replay.json()["cart"], first.json()["cart"])
        self.assertEqual(self.client.get("/api/cart").json()["totalItemCount"], 2)

    def test_idempotency_key_conflict_returns_409(self) -> None:
        self.add(quantity=1)
        response = self.add(quantity=2)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "E_IDEMPOTENCY_CONFLICT")

    def test_invalid_quantity_returns_400(self) -> None:
        for quantity in (0, 100, True, "2", 1.5):
            with self.subTest(quantity=quantity):
                response = self.add(quantity=quantity)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"]["code"], "E_VALIDATION")

    def test_client_supplied_price_is_rejected(self) -> None:
        response = self.client.post(
            "/api/cart/items",
            json={"skuId": "graphite-xs", "quantity": 1, "priceMinor": 1},
            headers={"Idempotency-Key": "key-price"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "E_VALIDATION")

    def test_missing_idempotency_key_returns_400(self) -> None:
        response = self.client.post(
            "/api/cart/items", json={"skuId": "graphite-xs", "quantity": 1}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "E_VALIDATION")

    def test_blank_or_oversized_idempotency_key_returns_400(self) -> None:
        for key in ("", "   ", "x" * 129):
            with self.subTest(key=key):
                response = self.add(key=key)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"]["code"], "E_VALIDATION")
        self.assertEqual(self.client.get("/api/cart").json()["totalItemCount"], 0)

    def test_missing_sku_id_returns_400(self) -> None:
        response = self.client.post(
            "/api/cart/items",
            json={"quantity": 1},
            headers={"Idempotency-Key": "key-missing-sku"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "E_VALIDATION")

    def test_blank_sku_id_returns_400(self) -> None:
        response = self.add(sku="")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "E_VALIDATION")

    def test_unknown_sku_returns_404(self) -> None:
        response = self.add(sku="sage-l")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "E_SKU_NOT_FOUND")

    def test_insufficient_stock_returns_409_with_details(self) -> None:
        response = self.add(sku="sand-m", quantity=2)
        self.assertEqual(response.status_code, 409)
        body = response.json()
        self.assertEqual(body["error"]["code"], "E_INSUFFICIENT_STOCK")
        self.assertEqual(body["error"]["details"]["available"], 1)
        self.assertEqual(body["error"]["details"]["requested"], 2)
        self.assertEqual(body["error"]["details"]["skuId"], "sand-m")

    def test_stock_race_through_http_reserves_only_one_unit(self) -> None:
        attempts = 12
        barrier = threading.Barrier(attempts)
        results: list[int] = []
        lock = threading.Lock()

        def worker(index: int) -> None:
            barrier.wait(timeout=5)
            response = self.add(sku="sand-m", key=f"race-{index}")
            with lock:
                results.append(response.status_code)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(attempts)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

        self.assertEqual(results.count(201), 1)
        self.assertEqual(results.count(409), attempts - 1)
        self.assertEqual(self.client.get("/api/cart").json()["totalItemCount"], 1)

    def test_clear_cart_restores_stock_and_empties_cart(self) -> None:
        self.add(quantity=2)
        before = self.service.get_product(PRODUCT_ID)
        self.assertEqual(
            next(sku for sku in before["skus"] if sku["id"] == "graphite-xs")[
                "availableQuantity"
            ],
            2,
        )

        response = self.client.delete("/api/cart")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["restoredItemCount"], 2)
        self.assertEqual(body["cart"]["totalItemCount"], 0)
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        after = self.client.get(f"/api/products/{PRODUCT_ID}").json()
        self.assertEqual(
            next(sku for sku in after["skus"] if sku["id"] == "graphite-xs")[
                "availableQuantity"
            ],
            4,
        )

    def test_clear_empty_cart_is_idempotent(self) -> None:
        response = self.client.delete("/api/cart")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["restoredItemCount"], 0)

    def test_replay_after_clear_does_not_restore_the_cart(self) -> None:
        self.add(quantity=2)
        self.client.delete("/api/cart")
        stock_after_clear = self.client.get(f"/api/products/{PRODUCT_ID}").json()

        replay = self.add(quantity=2)

        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(self.client.get("/api/cart").json()["items"], [])
        self.assertEqual(
            self.client.get(f"/api/products/{PRODUCT_ID}").json(), stock_after_clear
        )

    def test_cors_preflight_allows_delete(self) -> None:
        response = self.client.options(
            "/api/cart",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "DELETE",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("DELETE", response.headers["access-control-allow-methods"])

    def test_unexpected_failure_returns_generic_500(self) -> None:
        class BrokenService(PdpService):
            def get_product(self, product_id: str):  # type: ignore[no-untyped-def]
                raise RuntimeError("database exploded")

        client = TestClient(create_app(BrokenService()), raise_server_exceptions=False)
        response = client.get(f"/api/products/{PRODUCT_ID}")
        self.assertEqual(response.status_code, 500)
        body = response.json()["error"]
        self.assertEqual(body["code"], "E_INTERNAL")
        self.assertNotIn("database exploded", str(body))


if __name__ == "__main__":
    unittest.main()
