#!/usr/bin/env python3
"""Task B 可执行启动器。

运行命令（仓库根目录）：
    python3 B/run_optimiser.py < B/tests/fixtures/example.txt
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from fulfilment_cli import main  # noqa: E402

if __name__ == "__main__":
    main()
