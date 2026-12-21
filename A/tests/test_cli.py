"""Task A CLI 端到端、文件结构错误与大命令量测试。"""

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cli import InputFormatError, process_lines  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "example.txt"
RUNNER = Path(__file__).resolve().parent.parent / "run_ledger.py"


class TestCliProcessLines(unittest.TestCase):
    def test_example_matches_expected_output(self) -> None:
        lines = FIXTURE.read_text().splitlines()
        expected = [
            "OK 10 4",
            "REJECTED 10 4",
            "OK 8 2",
            "OK 8 0",
            "OK 11 0",
            "DUPLICATE 11 0",
            "OPEN 0",
        ]
        self.assertEqual(process_lines(lines), expected)

    def test_open_reservation_listing(self) -> None:
        lines = [
            "20 4",
            "RESERVE e1 b 7",
            "RESERVE e2 a 5",
            "SHIP e3 b 2",
            "RELEASE e4 a 5",
        ]
        expected = [
            "OK 20 7",
            "OK 20 12",
            "OK 18 10",
            "OK 18 5",
            "OPEN 1",
            "b 5",
        ]
        self.assertEqual(process_lines(lines), expected)

    def test_open_reservations_use_ascii_order(self) -> None:
        lines = [
            "20 2",
            "RESERVE e1 o2 1",
            "RESERVE e2 o10 1",
        ]
        self.assertEqual(process_lines(lines)[-3:], ["OPEN 2", "o10 1", "o2 1"])

    def test_malformed_command_does_not_stop_processing(self) -> None:
        lines = [
            "10 3",
            "RESERVE bad o1 0",
            "RESERVE good o1 4",
            "UNKNOWN e1 o1 1",
        ]
        self.assertEqual(
            process_lines(lines),
            ["REJECTED 10 0", "OK 10 4", "REJECTED 10 4", "OPEN 1", "o1 4"],
        )

    def test_multiple_open_reservations_sorted_after_mixed_commands(self) -> None:
        lines = [
            "15 5",
            "RESERVE e1 o2 3",
            "RESERVE e2 o10 4",
            "SHIP e3 o2 1",
            "RELEASE e4 o10 1",
            "RESTOCK e5 2",
        ]
        expected = [
            "OK 15 3",
            "OK 15 7",
            "OK 14 6",
            "OK 14 5",
            "OK 16 5",
            "OPEN 2",
            "o10 3",
            "o2 2",
        ]
        self.assertEqual(process_lines(lines), expected)

    def test_crlf_and_whitespace_lines(self) -> None:
        lines = ["10 2\r", "  RESERVE\te1   o1  4  \r", "RESTOCK e2 1\r"]
        self.assertEqual(process_lines(lines), ["OK 10 4", "OK 11 4", "OPEN 1", "o1 4"])

    def test_unicode_digit_quantity_returns_rejected(self) -> None:
        lines = ["10 1", "RESERVE e1 o1 ３"]
        self.assertEqual(process_lines(lines), ["REJECTED 10 0", "OPEN 0"])


class TestInputFileValidation(unittest.TestCase):
    def test_empty_input_raises(self) -> None:
        with self.assertRaises(InputFormatError):
            process_lines([])

    def test_malformed_headers_raise(self) -> None:
        headers = (
            "not-a-header",
            "-1 1",
            f"{10**12 + 1} 1",
            "10 0",
            "10 200001",
            "10 1.5",
            "10 +1",
            "10 1 extra",
        )
        for header in headers:
            with self.subTest(header=header):
                with self.assertRaises(InputFormatError):
                    process_lines([header])

    def test_command_count_must_match_header(self) -> None:
        inputs = (
            ["10 2", "RESTOCK e1 1"],
            ["10 1", "RESTOCK e1 1", "RESTOCK e2 1"],
        )
        for lines in inputs:
            with self.subTest(lines=lines):
                with self.assertRaises(InputFormatError):
                    process_lines(lines)


class TestExecutable(unittest.TestCase):
    def test_sample_through_real_process(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(RUNNER)],
            input=FIXTURE.read_text(),
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(
            completed.stdout,
            "OK 10 4\nREJECTED 10 4\nOK 8 2\nOK 8 0\nOK 11 0\nDUPLICATE 11 0\nOPEN 0\n",
        )
        self.assertEqual(completed.stderr, "")

    def test_invalid_header_exits_nonzero(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(RUNNER)],
            input="10 0\n",
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(completed.stdout, "")
        self.assertIn("input error:", completed.stderr)

    def test_command_count_mismatch_exits_two(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(RUNNER)],
            input="10 2\nRESTOCK e1 1\n",
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(completed.stdout, "")
        self.assertIn("input error:", completed.stderr)

    def test_crlf_input_through_executable(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(RUNNER)],
            input="0 1\r\nRESTOCK e1 5\r\n",
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "OK 5 0\nOPEN 0\n")

    def test_extra_trailing_blank_line_is_rejected(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(RUNNER)],
            input="10 1\nRESTOCK e1 5\n\n",
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(completed.stdout, "")
        self.assertIn("input error:", completed.stderr)

    def test_two_hundred_thousand_commands(self) -> None:
        count = 200_000
        lines = [f"0 {count}"]
        lines.extend(f"RESTOCK e{i} 1" for i in range(count))

        output = process_lines(lines)

        self.assertEqual(len(output), count + 1)
        self.assertEqual(output[0], "OK 1 0")
        self.assertEqual(output[-2], f"OK {count} 0")
        self.assertEqual(output[-1], "OPEN 0")


if __name__ == "__main__":
    unittest.main()
