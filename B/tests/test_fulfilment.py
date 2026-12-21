"""Task B 正向、边界、优先级和字典序测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fulfilment import (  # noqa: E402
    FulfilmentResult,
    ProblemValidationError,
    Warehouse,
    solve,
)


def allocations(result: FulfilmentResult) -> list[tuple[str, int]]:
    return [(item.warehouse_id, item.quantity) for item in result.allocations]


class TestObjectivePriorities(unittest.TestCase):
    def test_example(self) -> None:
        result = solve(
            [
                Warehouse("AU", 5, 8, 2),
                Warehouse("CN", 7, 20, 1),
                Warehouse("US", 4, 3, 4),
            ],
            7,
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.warehouse_count, 1)
        self.assertEqual(result.total_cost, 27)
        self.assertEqual(allocations(result), [("CN", 7)])

    def test_minimum_count_beats_lower_cost_multiwarehouse_solution(self) -> None:
        result = solve(
            [
                Warehouse("A", 7, 100, 100),
                Warehouse("B", 4, 0, 0),
                Warehouse("C", 4, 0, 0),
            ],
            7,
        )
        self.assertEqual(result.warehouse_count, 1)
        self.assertEqual(result.total_cost, 800)
        self.assertEqual(allocations(result), [("A", 7)])

    def test_cost_beats_warehouse_id_when_count_is_equal(self) -> None:
        result = solve([Warehouse("A", 5, 0, 10), Warehouse("B", 5, 1, 1)], 5)
        self.assertEqual(result.warehouse_count, 1)
        self.assertEqual(result.total_cost, 6)
        self.assertEqual(allocations(result), [("B", 5)])

    def test_fixed_cost_is_included(self) -> None:
        result = solve([Warehouse("A", 5, 100, 0), Warehouse("B", 5, 1, 1)], 5)
        self.assertEqual(allocations(result), [("B", 5)])
        self.assertEqual(result.total_cost, 6)

    def test_zero_costs_are_valid(self) -> None:
        result = solve([Warehouse("A", 2, 0, 0), Warehouse("B", 2, 0, 0)], 4)
        self.assertEqual(result.warehouse_count, 2)
        self.assertEqual(result.total_cost, 0)
        self.assertEqual(allocations(result), [("A", 2), ("B", 2)])


class TestFeasibilityAndBoundaries(unittest.TestCase):
    def test_impossible_when_total_stock_is_less_than_quantity(self) -> None:
        self.assertIsNone(solve([Warehouse("A", 4, 0, 1), Warehouse("B", 5, 0, 1)], 10))

    def test_all_zero_stock_is_impossible(self) -> None:
        self.assertIsNone(solve([Warehouse("A", 0, 0, 0), Warehouse("B", 0, 1, 1)], 1))

    def test_zero_stock_warehouse_is_ignored(self) -> None:
        result = solve(
            [Warehouse("Z", 0, 100, 100), Warehouse("A", 3, 1, 1), Warehouse("B", 2, 0, 0)],
            3,
        )
        self.assertEqual(result.warehouse_count, 1)
        self.assertEqual(result.total_cost, 4)
        self.assertEqual(allocations(result), [("A", 3)])

    def test_total_stock_exactly_equals_quantity(self) -> None:
        result = solve([Warehouse("A", 2, 1, 1), Warehouse("B", 3, 1, 1)], 5)
        self.assertEqual(result.warehouse_count, 2)
        self.assertEqual(result.total_cost, 7)
        self.assertEqual(allocations(result), [("A", 2), ("B", 3)])

    def test_quantity_one(self) -> None:
        result = solve([Warehouse("A", 0, 0, 0), Warehouse("B", 1, 0, 0)], 1)
        self.assertEqual(allocations(result), [("B", 1)])

    def test_large_costs_use_python_integer_and_64_bit_storage(self) -> None:
        result = solve([Warehouse("A", 2000, 10**6, 10**6)], 2000)
        self.assertEqual(result.total_cost, 2_001_000_000)
        self.assertEqual(allocations(result), [("A", 2000)])

    def test_large_quantity_and_many_warehouses(self) -> None:
        warehouses = [Warehouse(f"W{index:02d}", 100, 0, 1) for index in range(30)]
        result = solve(warehouses, 2000)
        self.assertEqual(result.warehouse_count, 20)
        self.assertEqual(result.total_cost, 2000)
        self.assertEqual(
            allocations(result),
            [(f"W{index:02d}", 100) for index in range(20)],
        )

    def test_maximum_used_warehouse_count(self) -> None:
        # 29 个仓库最多提供 1943 件，故 K=30，覆盖最大 DP 状态规模。
        warehouses = [Warehouse(f"W{index:02d}", 67, 0, 1) for index in range(30)]
        result = solve(warehouses, 2000)
        self.assertEqual(result.warehouse_count, 30)
        self.assertEqual(result.total_cost, 2000)
        self.assertEqual(sum(item.quantity for item in result.allocations), 2000)
        self.assertEqual(len(result.allocations), 30)
        self.assertEqual(
            [item.warehouse_id for item in result.allocations],
            [f"W{index:02d}" for index in range(30)],
        )


class TestLexicographicTieBreaking(unittest.TestCase):
    def test_equal_cost_single_warehouse_uses_smallest_id(self) -> None:
        result = solve([Warehouse("B", 5, 0, 1), Warehouse("A", 5, 0, 1)], 5)
        self.assertEqual(allocations(result), [("A", 5)])

    def test_equal_cost_allocation_uses_smallest_quantity(self) -> None:
        result = solve(
            [Warehouse("C", 4, 0, 1), Warehouse("B", 4, 0, 1), Warehouse("A", 4, 0, 1)],
            5,
        )
        self.assertEqual(result.warehouse_count, 2)
        self.assertEqual(result.total_cost, 5)
        self.assertEqual(allocations(result), [("A", 1), ("B", 4)])

    def test_input_order_does_not_change_sorted_output(self) -> None:
        result = solve(
            [Warehouse("B", 4, 0, 1), Warehouse("A", 4, 0, 1), Warehouse("C", 4, 0, 1)],
            5,
        )
        self.assertEqual(allocations(result), [("A", 1), ("B", 4)])

    def test_variable_length_ids_use_ascii_lexicographic_order(self) -> None:
        result = solve(
            [Warehouse("B", 3, 0, 1), Warehouse("AA", 3, 0, 1), Warehouse("A", 3, 0, 1)],
            3,
        )
        self.assertEqual(result.warehouse_count, 1)
        self.assertEqual(result.total_cost, 3)
        self.assertEqual(allocations(result), [("A", 3)])

    def test_variable_length_ids_in_multiwarehouse_tie(self) -> None:
        # A+B 与 AA+B 两种两仓库方案费用都为 4；按首项 "A" < "AA" 选择 A+B。
        result = solve(
            [Warehouse("A", 1, 0, 1), Warehouse("AA", 2, 0, 1), Warehouse("B", 3, 0, 1)],
            4,
        )
        self.assertEqual(result.warehouse_count, 2)
        self.assertEqual(result.total_cost, 4)
        self.assertEqual(allocations(result), [("A", 1), ("B", 3)])

    def test_multiple_equal_cost_multiwarehouse_schemes(self) -> None:
        # 所有单位费用相同：A1 B2 优于 A2 B1、A1 C2 等并列方案。
        result = solve(
            [Warehouse("A", 2, 0, 1), Warehouse("B", 2, 0, 1), Warehouse("C", 2, 0, 1)],
            3,
        )
        self.assertEqual(result.warehouse_count, 2)
        self.assertEqual(result.total_cost, 3)
        self.assertEqual(allocations(result), [("A", 1), ("B", 2)])


class TestInputValidation(unittest.TestCase):
    def test_invalid_quantity(self) -> None:
        for quantity in (0, 2001, -1, True, 1.5, "1", None):
            with self.subTest(quantity=quantity):
                with self.assertRaises(ProblemValidationError):
                    solve([Warehouse("A", 1, 0, 0)], quantity)  # type: ignore[arg-type]

    def test_invalid_warehouse_fields(self) -> None:
        cases = (
            Warehouse("A", -1, 0, 0),
            Warehouse("A", 2001, 0, 0),
            Warehouse("A", 1, -1, 0),
            Warehouse("A", 1, 10**6 + 1, 0),
            Warehouse("A", 1, 0, -1),
            Warehouse("A", 1, 0, 10**6 + 1),
            Warehouse("仓", 1, 0, 0),
        )
        for warehouse in cases:
            with self.subTest(warehouse=warehouse):
                with self.assertRaises(ProblemValidationError):
                    solve([warehouse], 1)

    def test_invalid_field_types_and_empty_id(self) -> None:
        cases = (
            Warehouse("", 1, 0, 0),
            Warehouse("A", True, 0, 0),
            Warehouse("A", 1.5, 0, 0),
            Warehouse("A", 1, True, 0),
            Warehouse("A", 1, 0, 1.5),
            Warehouse("A", 1, 0, "1"),
        )
        for warehouse in cases:
            with self.subTest(warehouse=warehouse):
                with self.assertRaises(ProblemValidationError):
                    solve([warehouse], 1)  # type: ignore[list-item]

    def test_empty_warehouse_list_is_rejected(self) -> None:
        with self.assertRaises(ProblemValidationError):
            solve([], 1)

    def test_non_warehouse_element_is_rejected(self) -> None:
        with self.assertRaises(ProblemValidationError):
            solve([object()], 1)  # type: ignore[list-item]

    def test_duplicate_ids_are_rejected(self) -> None:
        with self.assertRaises(ProblemValidationError):
            solve([Warehouse("A", 1, 0, 0), Warehouse("A", 1, 0, 0)], 1)

    def test_warehouse_count_limit(self) -> None:
        with self.assertRaises(ProblemValidationError):
            solve([Warehouse(str(index), 1, 0, 0) for index in range(31)], 1)


if __name__ == "__main__":
    unittest.main()
