"""Handoff 桌面应用极薄启动入口（已移除全部 CLI 子命令转发）。"""

from __future__ import annotations

from hub.desktop.main import run_desktop


def main() -> None:
    raise SystemExit(run_desktop())


if __name__ == "__main__":
    main()
