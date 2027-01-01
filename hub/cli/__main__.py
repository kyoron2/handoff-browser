"""支持通过 ``python -m hub.cli`` 运行 Handoff 独立 CLI。"""

from __future__ import annotations

from hub.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
