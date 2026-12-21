#!/usr/bin/env python3
"""Task A 可执行启动器。

运行命令（仓库根目录）：
    python3 A/run_ledger.py < A/tests/fixtures/example.txt
    或交互输入后按 Ctrl-D 结束输入。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from cli import main  # noqa: E402

if __name__ == "__main__":
    main()
