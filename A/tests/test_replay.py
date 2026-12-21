"""Task A 幂等重放专项测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ledger import DUPLICATE, OK, REJECTED, Ledger  # noqa: E402


class TestSuccessfulReplay(unittest.TestCase):
    def assert_duplicate_unchanged(self, ledger: Ledger, replay: str) -> None:
        before = (ledger.on_hand, ledger.reserved, ledger.open_reservations())
        result = ledger.process(replay)
        self.assertEqual(result.status, DUPLICATE)
        self.assertEqual((ledger.on_hand, ledger.reserved, ledger.open_reservations()), before)

    def test_reserve_replay_does_not_reserve_twice(self) -> None:
        ledger = Ledger(10)
        self.assertEqual(ledger.process("RESERVE e1 o1 4").status, OK)
        self.assert_duplicate_unchanged(ledger, "RESERVE e1 o1 4")

    def test_release_replay_does_not_release_twice(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE setup o1 4")
        self.assertEqual(ledger.process("RELEASE e1 o1 3").status, OK)
        self.assert_duplicate_unchanged(ledger, "RELEASE e1 o1 3")

    def test_ship_replay_does_not_ship_twice(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE setup o1 4")
        self.assertEqual(ledger.process("SHIP e1 o1 3").status, OK)
        self.assert_duplicate_unchanged(ledger, "SHIP e1 o1 3")

    def test_restock_replay_does_not_restock_twice(self) -> None:
        ledger = Ledger(10)
        self.assertEqual(ledger.process("RESTOCK e1 3").status, OK)
        self.assert_duplicate_unchanged(ledger, "RESTOCK e1 3")


class TestRejectedReplay(unittest.TestCase):
    def test_rejected_reserve_is_not_retried_after_restock(self) -> None:
        ledger = Ledger(0)
        self.assertEqual(ledger.process("RESERVE e1 o1 1").status, REJECTED)
        ledger.process("RESTOCK e2 10")

        result = ledger.process("RESERVE e1 o1 1")
        self.assertEqual(result.status, DUPLICATE)
        self.assertEqual((ledger.on_hand, ledger.reserved), (10, 0))
        self.assertEqual(ledger.open_reservations(), [])

    def test_rejected_release_and_ship_are_processed(self) -> None:
        for verb in ("RELEASE", "SHIP"):
            with self.subTest(verb=verb):
                ledger = Ledger(10)
                ledger.process("RESERVE setup o1 2")
                self.assertEqual(ledger.process(f"{verb} e1 o1 3").status, REJECTED)
                before = (ledger.on_hand, ledger.reserved, ledger.open_reservations())

                result = ledger.process(f"{verb} e1 o1 1")
                self.assertEqual(result.status, DUPLICATE)
                self.assertEqual((ledger.on_hand, ledger.reserved, ledger.open_reservations()), before)

    def test_same_event_with_different_command_is_duplicate(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESERVE e1 o1 2")
        result = ledger.process("RESTOCK e1 100")
        self.assertEqual(result.status, DUPLICATE)
        self.assertEqual((ledger.on_hand, ledger.reserved), (10, 2))

    def test_rejected_unknown_order_operations_replay_as_duplicate(self) -> None:
        for verb in ("RELEASE", "SHIP"):
            with self.subTest(verb=verb):
                ledger = Ledger(10)
                ledger.process("RESERVE setup o1 3")
                self.assertEqual(ledger.process(f"{verb} e1 ghost 1").status, REJECTED)
                before = (ledger.on_hand, ledger.reserved, ledger.open_reservations())

                result = ledger.process(f"{verb} e1 ghost 1")
                self.assertEqual(result.status, DUPLICATE)
                self.assertEqual((ledger.on_hand, ledger.reserved, ledger.open_reservations()), before)

    def test_repeated_replays_stay_duplicate(self) -> None:
        ledger = Ledger(10)
        ledger.process("RESTOCK e1 2")
        self.assertEqual(ledger.process("RESTOCK e1 2").status, DUPLICATE)
        self.assertEqual(ledger.process("RESTOCK e1 2").status, DUPLICATE)
        self.assertEqual(ledger.on_hand, 12)


class TestMalformedReplay(unittest.TestCase):
    def test_malformed_event_can_be_reused_by_valid_command(self) -> None:
        ledger = Ledger(10)
        self.assertEqual(ledger.process("RESERVE e1 o1 0").status, REJECTED)
        self.assertEqual(ledger.process("RESERVE e1 o1 1").status, OK)

    def test_format_validation_precedes_duplicate_check(self) -> None:
        # malformed 始终为 REJECTED；它不能改变已有事件的库存处理结果。
        ledger = Ledger(10)
        ledger.process("RESTOCK e1 1")
        result = ledger.process("RESTOCK e1 0")
        self.assertEqual((result.status, result.on_hand), (REJECTED, 11))
        self.assertEqual(ledger.process("RESTOCK e1 1").status, DUPLICATE)
        self.assertEqual(ledger.on_hand, 11)


if __name__ == "__main__":
    unittest.main()
