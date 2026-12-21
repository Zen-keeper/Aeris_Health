"""Task A 输入约束与状态不变量测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ledger import MAX_QUANTITY, OK, REJECTED, Ledger  # noqa: E402


class TestInputConstraints(unittest.TestCase):
    def test_initial_stock_must_be_within_constraint(self) -> None:
        for value in (-1, 10**12 + 1, True, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    Ledger(value)  # type: ignore[arg-type]

    def test_quantity_upper_bound(self) -> None:
        ledger = Ledger(MAX_QUANTITY)
        result = ledger.process(f"RESERVE e1 o1 {MAX_QUANTITY + 1}")
        self.assertEqual((result.status, result.on_hand, result.reserved), (REJECTED, MAX_QUANTITY, 0))

        # 超范围是格式错误，不消耗 event_id；合法重试可以成功。
        self.assertEqual(ledger.process(f"RESERVE e1 o1 {MAX_QUANTITY}").status, OK)

    def test_event_and_order_ids_must_be_ascii_tokens(self) -> None:
        commands = (
            "RESERVE 事件 o1 1",
            "RESERVE e1 订单 1",
            "RESERVE e\x00 o1 1",
            "RESTOCK 补货 1",
        )
        for command in commands:
            with self.subTest(command=command):
                ledger = Ledger(10)
                result = ledger.process(command)
                self.assertEqual(result.status, REJECTED)
                self.assertEqual((ledger.on_hand, ledger.reserved), (10, 0))

    def test_ascii_punctuation_is_allowed_in_tokens(self) -> None:
        ledger = Ledger(10)
        result = ledger.process("RESERVE e-1! o#2 1")
        self.assertEqual(result.status, OK)
        self.assertEqual(ledger.open_reservations(), [("o#2", 1)])

    def test_restock_quantity_validation_and_event_not_consumed(self) -> None:
        invalid = ("0", "-5", str(MAX_QUANTITY + 1), "1.5", "abc", "３")
        for raw in invalid:
            with self.subTest(raw=raw):
                ledger = Ledger(0)
                before = (ledger.on_hand, ledger.reserved, ledger.open_reservations())

                result = ledger.process(f"RESTOCK e1 {raw}")
                self.assertEqual(result.status, REJECTED)
                self.assertEqual((ledger.on_hand, ledger.reserved, ledger.open_reservations()), before)

                # malformed 不消耗 event_id；随后的合法命令可正常执行
                self.assertEqual(ledger.process(f"RESTOCK e1 {MAX_QUANTITY}").status, OK)
                self.assertEqual(ledger.on_hand, MAX_QUANTITY)

    def test_verbs_are_case_sensitive_and_malformed_verb_not_recorded(self) -> None:
        ledger = Ledger(5)
        for command in ("restock e1 1", "Reserve e1 o1 1", "ship e1 o1 1"):
            with self.subTest(command=command):
                result = ledger.process(command)
                self.assertEqual(result.status, REJECTED)
                self.assertEqual((ledger.on_hand, ledger.reserved), (5, 0))

        self.assertEqual(ledger.process("RESTOCK e1 1").status, OK)
        self.assertEqual(ledger.on_hand, 6)

    def test_extra_whitespace_and_tabs_are_token_separators(self) -> None:
        ledger = Ledger(10)
        result = ledger.process("  RESERVE\t e7   o1\t4  ")
        self.assertEqual((result.status, result.on_hand, result.reserved), (OK, 10, 4))
        self.assertEqual(ledger.open_reservations(), [("o1", 4)])


class TestStateInvariants(unittest.TestCase):
    def test_mixed_operations_preserve_inventory_invariants(self) -> None:
        ledger = Ledger(100)
        commands = (
            "RESERVE e1 o2 30",
            "RESERVE e2 o1 20",
            "SHIP e3 o2 10",
            "RELEASE e4 o1 5",
            "RESERVE e5 o3 200",  # 业务拒绝
            "RESTOCK e6 50",
            "RESERVE e7 o3 60",
            "SHIP e8 o3 60",
        )
        for command in commands:
            ledger.process(command)
            self.assertGreaterEqual(ledger.on_hand, 0)
            self.assertGreaterEqual(ledger.reserved, 0)
            self.assertEqual(ledger.available(), ledger.on_hand - ledger.reserved)
            self.assertEqual(ledger.reserved, sum(dict(ledger.open_reservations()).values()))


if __name__ == "__main__":
    unittest.main()
