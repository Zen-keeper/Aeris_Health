"""用固定随机种子的小规模穷举 oracle 校验 DP 和字典序回溯。"""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fulfilment import Warehouse, solve  # noqa: E402


def brute_force(warehouses: list[Warehouse], quantity: int):
    ordered = sorted(warehouses, key=lambda warehouse: warehouse.warehouse_id)
    best = None
    path: list[tuple[str, int]] = []

    def visit(index: int, remaining: int, used: int, cost: int) -> None:
        nonlocal best
        if index == len(ordered):
            if remaining == 0:
                candidate = (used, cost, tuple(path))
                if best is None or candidate < best:
                    best = candidate
            return

        warehouse = ordered[index]
        visit(index + 1, remaining, used, cost)
        for allocated in range(1, min(warehouse.stock, remaining) + 1):
            path.append((warehouse.warehouse_id, allocated))
            visit(
                index + 1,
                remaining - allocated,
                used + 1,
                cost + warehouse.fixed_cost + warehouse.unit_cost * allocated,
            )
            path.pop()

    visit(0, quantity, 0, 0)
    return best


class TestAgainstExhaustiveOracle(unittest.TestCase):
    def test_random_small_cases(self) -> None:
        rng = random.Random(20261220)
        ids = ["A", "B", "C", "D", "E", "F"]
        for case_number in range(250):
            count = rng.randint(1, 6)
            quantity = rng.randint(1, 15)
            selected_ids = ids[:count]
            rng.shuffle(selected_ids)
            warehouses = [
                Warehouse(
                    warehouse_id,
                    rng.randint(0, 7),
                    rng.randint(0, 5),
                    rng.randint(0, 5),
                )
                for warehouse_id in selected_ids
            ]

            expected = brute_force(warehouses, quantity)
            actual = solve(warehouses, quantity)
            if expected is None:
                self.assertIsNone(actual, (case_number, warehouses, quantity))
                continue

            self.assertIsNotNone(actual, (case_number, warehouses, quantity, expected))
            observed = (
                actual.warehouse_count,
                actual.total_cost,
                tuple((item.warehouse_id, item.quantity) for item in actual.allocations),
            )
            self.assertEqual(observed, expected, (case_number, warehouses, quantity))

    def test_repeated_solve_is_deterministic(self) -> None:
        warehouses = [Warehouse("B", 3, 2, 1), Warehouse("A", 3, 2, 1)]
        first = solve(warehouses, 4)
        second = solve(list(reversed(warehouses)), 4)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
