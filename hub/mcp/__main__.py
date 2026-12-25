"""handoff-mcp.exe 与 ``python -m hub.mcp`` 的唯一启动入口。"""

from __future__ import annotations

from hub.mcp.server import run_mcp_stdio


def main() -> int:
    return run_mcp_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
