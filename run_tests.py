"""仓库级测试入口：一次性运行 A/B/C/app 全部自动化测试。

运行命令（仓库根目录）：
    python3 run_tests.py
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODULES = ("A", "B", "C", "app")


def main() -> int:
    # 让各模块的源码目录可被导入；仓库根目录加入路径以解析 A.tests / app.tests 等包
    sys.path.insert(0, str(ROOT))
    for module in MODULES:
        sys.path.insert(0, str(ROOT / module / "src"))

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for module in MODULES:
        tests_dir = ROOT / module / "tests"
        suite.addTests(loader.discover(str(tests_dir), top_level_dir=str(ROOT)))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
