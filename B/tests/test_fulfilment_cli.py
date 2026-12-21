"""Task B 输入解析、输出格式和真实可执行入口测试。"""

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fulfilment_cli import InputFormatError, process_text  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "example.txt"
RUNNER = Path(__file__).resolve().parent.parent / "run_optimiser.py"


class TestProcessText(unittest.TestCase):
    def test_example_output(self) -> None:
        self.assertEqual(process_text(FIXTURE.read_text()), "1 27\nCN 7\n")

    def test_impossible_output(self) -> None:
        self.assertEqual(process_text("1 5\nA 4 0 1\n"), "-1\n")

    def test_sorted_allocation_output(self) -> None:
        text = "3 5\nC 4 0 1\nB 4 0 1\nA 4 0 1\n"
        self.assertEqual(process_text(text), "2 5\nA 1\nB 4\n")

    def test_crlf_input(self) -> None:
        self.assertEqual(process_text("1 1\r\nA 1 0 0\r\n"), "1 0\nA 1\n")

    def test_maximum_quantity_through_cli(self) -> None:
        text = "2 2000\nA 2000 0 1\nB 2000 0 1\n"
        self.assertEqual(process_text(text), "1 2000\nA 2000\n")


class TestInputErrors(unittest.TestCase):
    def test_invalid_inputs(self) -> None:
        inputs = (
            "",
            "1\n",
            "1 1 extra\nA 1 0 0\n",
            "0 1\n",
            "31 1\n",
            "x 1\nA 1 0 0\n",
            "１ 1\nA 1 0 0\n",
            "1 0\nA 1 0 0\n",
            "1 -1\nA 1 0 0\n",
            "1 2001\nA 1 0 0\n",
            "2 1\nA 1 0 0\n",
            "1 1\nA 1 0 0\nB 1 0 0\n",
            "1 1\nA 1 0 0\n\n",
            "1 1\nA 1 0\n",
            "1 1\n仓 1 0 0\n",
            "2 1\nA 1 0 0\nA 1 0 0\n",
            "1 1\nA -1 0 0\n",
            "1 1\nA 1.5 0 0\n",
            "1 1\nA +1 0 0\n",
            "1 1\nA 2001 0 0\n",
            "1 1\nA 1 -1 0\n",
            "1 1\nA 1 1000001 0\n",
            "1 1\nA 1 0 -1\n",
            "1 1\nA 1 0 1000001\n",
            "1 1\nA 1 0 x\n",
            "1 1\nA 1 0 ２\n",
        )
        for text in inputs:
            with self.subTest(text=text):
                with self.assertRaises(InputFormatError):
                    process_text(text)


class TestExecutable(unittest.TestCase):
    def run_cli(self, text: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(RUNNER)],
            input=text,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )

    def test_sample_through_real_process(self) -> None:
        completed = self.run_cli(FIXTURE.read_text())
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "1 27\nCN 7\n")
        self.assertEqual(completed.stderr, "")

    def test_invalid_input_exits_two_without_partial_output(self) -> None:
        completed = self.run_cli("1 0\nA 1 0 0\n")
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(completed.stdout, "")
        self.assertIn("input error:", completed.stderr)

    def test_impossible_order_exits_successfully(self) -> None:
        completed = self.run_cli("1 2\nA 1 0 0\n")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "-1\n")

    def test_crlf_input_through_real_process(self) -> None:
        completed = self.run_cli("1 1\r\nA 1 0 0\r\n")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "1 0\nA 1\n")


if __name__ == "__main__":
    unittest.main()
