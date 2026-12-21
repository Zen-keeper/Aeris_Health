"""TaskA 台账状态机测试：正向 / 边界 / 异常 / 幂等重放 / 开放预留排序。

运行命令（仓库根目录）：
    python3 -m unittest A.tests.test_ledger -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ledger import DUPLICATE, OK, REJECTED, Ledger  # noqa: E402


def statuses(ledger: Ledger, commands: list[str]) -> list[tuple[str, int, int]]:
    return [(r.status, r.on_hand, r.reserved) for r in (ledger.process(c) for c in commands)]


class TestExampleTrace(unittest.TestCase):
    """题目示例逐行比对。"""

    def test_example(self) -> None:
        ledger = Ledger(10)
        commands = [
            "RESERVE e1 o100 4",
            "RESERVE e2 o200 7",
            "SHIP e3 o100 2",
            "RELEASE e4 o100 2",
            "RESTOCK e5 3",
            "RESERVE e2 o999 1",
        ]
        expected = [
            (OK, 10, 4),
            (REJECTED, 10, 4),
            (OK, 8, 2),
            (OK, 8, 0),
            (OK, 11, 0),
            (DUPLICATE, 11, 0),
        ]
        self.assertEqual(statuses(ledger, commands), expected)
        self.assertEqual(ledger.open_reservations(), [])


class TestReservePositive(unittest.TestCase):
    def test_reserve_accumulates_same_order(self) -> None:
        ledger = Ledger(10)
        self.assertEqual(ledger.process("RESERVE e1 o1 3").status, OK)
        self.assertEqual(ledger.process("RESERVE e2 o1 3").status, OK)
        self.assertEqual((ledger.on_hand, ledger.reserved), (10, 6))
        self.assertEqual(ledger.open_reservations(), [("o1", 6)])

    def test_reserve_different_orders(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 oa 4")
        ledger.process("RESERVE e2 ob 3")
        self.assertEqual((ledger.on_hand, ledger.reserved), (10, 7))
        self.assertEqual(ledger.open_reservations(), [("oa", 4), ("ob", 3)])


class TestBoundary(unittest.TestCase):
    def test_reserve_exactly_available_succeeds(self) -> None:
        ledger = Ledger(10)
        result = ledger.process("RESERVE e1 o1 10")
        self.assertEqual((result.status, result.on_hand, result.reserved), (OK, 10, 10))
        self.assertEqual(ledger.available(), 0)

    def test_zero_initial_stock_cannot_reserve(self) -> None:
        ledger = Ledger(0)
        result = ledger.process("RESERVE e1 o1 1")
        self.assertEqual((result.status, result.on_hand, result.reserved), (REJECTED, 0, 0))

    def test_minimum_quantity_one(self) -> None:
        ledger = Ledger(1)
        result = ledger.process("RESERVE e1 o1 1")
        self.assertEqual((result.status, result.on_hand, result.reserved), (OK, 1, 1))

    def test_release_exact_reservation_clears_order(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 4")
        result = ledger.process("RELEASE e2 o1 4")
        self.assertEqual((result.status, result.on_hand, result.reserved), (OK, 10, 0))
        self.assertEqual(ledger.open_reservations(), [])

    def test_ship_exact_reservation_clears_order(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 4")
        result = ledger.process("SHIP e2 o1 4")
        self.assertEqual((result.status, result.on_hand, result.reserved), (OK, 6, 0))

    def test_large_quantities_no_overflow(self) -> None:
        big = 10**12
        ledger = Ledger(big)
        self.assertEqual(ledger.process(f"RESERVE e1 o1 {big}").status, OK)
        self.assertEqual(ledger.process(f"RESTOCK e2 {big}").status, OK)
        self.assertEqual((ledger.on_hand, ledger.reserved), (2 * big, big))

    def test_restock_increases_on_hand(self) -> None:
        ledger = Ledger(5)
        result = ledger.process("RESTOCK e1 3")
        self.assertEqual((result.status, result.on_hand, result.reserved), (OK, 8, 0))


class TestRejectionScenarios(unittest.TestCase):
    def test_reserve_insufficient_stock_rejected_and_unchanged(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 8")
        before = (ledger.on_hand, ledger.reserved)
        result = ledger.process("RESERVE e2 o2 3")
        self.assertEqual(result.status, REJECTED)
        self.assertEqual((ledger.on_hand, ledger.reserved), before)

    def test_release_exceeds_reserved_rejected(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 3")
        result = ledger.process("RELEASE e2 o1 4")
        self.assertEqual(result.status, REJECTED)
        self.assertEqual(ledger.reserved, 3)

    def test_ship_exceeds_reserved_rejected(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 3")
        result = ledger.process("SHIP e2 o1 4")
        self.assertEqual(result.status, REJECTED)
        self.assertEqual((ledger.on_hand, ledger.reserved), (10, 3))

    def test_release_unknown_order_rejected(self) -> None:
        ledger = Ledger(10)
        result = ledger.process("RELEASE e1 ghost 1")
        self.assertEqual(result.status, REJECTED)

    def test_ship_unknown_order_rejected(self) -> None:
        ledger = Ledger(10)
        result = ledger.process("SHIP e1 ghost 1")
        self.assertEqual(result.status, REJECTED)


class TestMalformedInput(unittest.TestCase):
    def assert_rejected_unchanged(self, ledger: Ledger, command: str) -> None:
        before = (ledger.on_hand, ledger.reserved, ledger.open_reservations())
        result = ledger.process(command)
        self.assertEqual(result.status, REJECTED)
        self.assertEqual((ledger.on_hand, ledger.reserved), (before[0], before[1]))
        self.assertEqual(ledger.open_reservations(), before[2])

    def test_unknown_verb(self) -> None:
        self.assert_rejected_unchanged(Ledger(10), "DELETE e1 o1 1")

    def test_wrong_arity_too_few(self) -> None:
        self.assert_rejected_unchanged(Ledger(10), "RESERVE e1 o1")

    def test_wrong_arity_too_many(self) -> None:
        self.assert_rejected_unchanged(Ledger(10), "RESERVE e1 o1 1 extra")

    def test_restock_wrong_arity(self) -> None:
        self.assert_rejected_unchanged(Ledger(10), "RESTOCK e1 o1 3")

    def test_non_integer_quantity(self) -> None:
        # 含全角/阿拉伯-印度数字，验证仅接受 ASCII 十进制数字
        for raw in ("3.0", "-2", "abc", "+3", "1e3", "0x10", "３", "٣"):
            with self.subTest(raw=raw):
                self.assert_rejected_unchanged(Ledger(10), f"RESERVE e1 o1 {raw}")

    def test_zero_quantity(self) -> None:
        self.assert_rejected_unchanged(Ledger(10), "RESERVE e1 o1 0")

    def test_blank_line(self) -> None:
        self.assert_rejected_unchanged(Ledger(10), "   ")

    def test_malformed_event_not_recorded(self) -> None:
        # 形态非法的命令不进入幂等集合：同一 event_id 后续合法命令仍可处理
        ledger = Ledger(10)
        self.assertEqual(ledger.process("RESERVE e9 o1 0").status, REJECTED)
        self.assertEqual(ledger.process("RESERVE e9 o1 1").status, OK)


class TestIdempotency(unittest.TestCase):
    def test_duplicate_after_ok_returns_duplicate_and_unchanged(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 4")
        before = (ledger.on_hand, ledger.reserved)
        result = ledger.process("RESERVE e1 o2 5")
        self.assertEqual(result.status, DUPLICATE)
        self.assertEqual((ledger.on_hand, ledger.reserved), before)

    def test_duplicate_after_rejected_is_duplicate(self) -> None:
        # 被业务拒绝的命令也记入幂等集合，重放返回 DUPLICATE（题目示例 e2）
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 8")
        self.assertEqual(ledger.process("RESERVE e2 o2 5").status, REJECTED)
        result = ledger.process("RESERVE e2 o3 1")
        self.assertEqual(result.status, DUPLICATE)

    def test_duplicate_different_verb_same_event(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 4")
        result = ledger.process("SHIP e1 o1 1")
        self.assertEqual(result.status, DUPLICATE)


class TestOpenReservations(unittest.TestCase):
    def test_sorted_by_order_id_and_filters_zero(self) -> None:
        ledger = Ledger(100)
        ledger.process("RESERVE e1 ob 5")
        ledger.process("RESERVE e2 oa 3")
        ledger.process("RESERVE e3 oc 2")
        # 部分释放 oa 至 0，应被过滤
        ledger.process("RELEASE e4 oa 3")
        self.assertEqual(ledger.open_reservations(), [("ob", 5), ("oc", 2)])

    def test_partial_ship_keeps_remainder(self) -> None:
        ledger = Ledger(100)
        ledger.process("RESERVE e1 o1 10")
        ledger.process("SHIP e2 o1 4")
        self.assertEqual(ledger.open_reservations(), [("o1", 6)])


class TestRejectedReserveNoPartialState(unittest.TestCase):
    def test_rejected_reserve_does_not_create_partial_reservation(self) -> None:
        ledger = Ledger(3)
        result = ledger.process("RESERVE e1 o1 4")
        self.assertEqual((result.status, result.on_hand, result.reserved), (REJECTED, 3, 0))
        self.assertEqual(ledger.open_reservations(), [])
        self.assertEqual(ledger.available(), 3)


class TestCrossOrderIsolation(unittest.TestCase):
    def test_ship_and_release_only_affect_target_order(self) -> None:
        ledger = Ledger(20)
        ledger.process("RESERVE e1 o1 6")
        ledger.process("RESERVE e2 o2 5")

        self.assertEqual(ledger.process("SHIP e3 o1 2").status, OK)
        self.assertEqual((ledger.on_hand, ledger.reserved), (18, 9))
        self.assertEqual(ledger.open_reservations(), [("o1", 4), ("o2", 5)])

        # o1 只剩 4：再发货 5 应整单拒绝，不能借用 o2 的预留量
        rejected = ledger.process("SHIP e4 o1 5")
        self.assertEqual(rejected.status, REJECTED)
        self.assertEqual((ledger.on_hand, ledger.reserved), (18, 9))
        self.assertEqual(ledger.open_reservations(), [("o1", 4), ("o2", 5)])

        self.assertEqual(ledger.process("RELEASE e5 o1 4").status, OK)
        self.assertEqual((ledger.on_hand, ledger.reserved), (18, 5))
        self.assertEqual(ledger.open_reservations(), [("o2", 5)])

        self.assertEqual(ledger.process("SHIP e6 o2 5").status, OK)
        self.assertEqual((ledger.on_hand, ledger.reserved), (13, 0))
        self.assertEqual(ledger.open_reservations(), [])


class TestMixedLifecycle(unittest.TestCase):
    def test_reserve_ship_release_with_rejection_and_restock(self) -> None:
        ledger = Ledger(10)
        commands = [
            "RESERVE e1 o1 6",
            "SHIP e2 o1 2",
            "RESERVE e3 o2 5",  # 可用仅 4，拒绝
            "RESTOCK e4 3",
            "RESERVE e5 o2 4",
            "SHIP e6 o1 4",     # 关闭 o1
            "SHIP e7 o1 1",     # o1 已无预留，拒绝
            "RELEASE e8 o2 4",  # 关闭 o2
        ]
        expected = [
            (OK, 10, 6),
            (OK, 8, 4),
            (REJECTED, 8, 4),
            (OK, 11, 4),
            (OK, 11, 8),
            (OK, 7, 4),
            (REJECTED, 7, 4),
            (OK, 7, 0),
        ]
        self.assertEqual(statuses(ledger, commands), expected)
        self.assertEqual(ledger.open_reservations(), [])


if __name__ == "__main__":
    unittest.main()
