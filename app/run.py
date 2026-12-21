"""Application entry point.

Run from the repository root:
    python3 app/run.py

Optional environment variables:
    HOST  bind address (default 127.0.0.1)
    PORT  bind port (default 8000)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Allow running without installing the package; src is added to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from pdp.web import main  # noqa: E402

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    main(host=host, port=port)
