"""Handoff 独立跨平台 CLI 应用入口（console script: ``handoff = hub.cli:main``）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from hub import __version__
from hub.browser.proxy import redact_proxy_url
from hub.cli.output import configure_stdio, emit_json, red
from hub.cli.parser import CLIUsageError, build_parser
from hub.core.errors import GuardrailBlockedError, HubError, NotFoundError, ValidationError


def _classify_error(exc: BaseException) -> tuple[int, str]:
    """将业务与运行期异常映射为稳定 CLI 退出码（1/2/3）与错误码。"""
    if isinstance(exc, CLIUsageError):
        return 2, "usage_error"
    if isinstance(exc, ValidationError):
        return 2, exc.error_code
    if isinstance(exc, (NotFoundError, GuardrailBlockedError)):
        return 3, exc.error_code
    if isinstance(exc, HubError):
        if exc.status_code in (403, 404):
            return 3, exc.error_code
        if exc.status_code == 400:
            return 2, exc.error_code
        return 1, exc.error_code
    if isinstance(exc, ValueError):
        return 2, "validation_error"
    if isinstance(exc, KeyboardInterrupt):
        return 1, "interrupted"
    return 1, "runtime_error"


def _emit_error(exc: BaseException, *, json_output: bool) -> int:
    exit_code, code = _classify_error(exc)
    raw_msg = "操作已被用户中断" if isinstance(exc, KeyboardInterrupt) else str(exc)
    safe_msg = redact_proxy_url(raw_msg or exc.__class__.__name__)
    if json_output:
        emit_json({"ok": False, "error": safe_msg, "code": code})
    else:
        print(red(f"错误 [{code}]: {safe_msg}"), file=sys.stderr)
    return exit_code


def _resolve_cli_data_dir(raw: str | None) -> Path | None:
    if not raw or not str(raw).strip():
        return None
    return Path(str(raw).strip()).expanduser().resolve()


def main(argv: list[str] | None = None) -> int:
    """Handoff CLI 统一主入口，返回 POSIX/Windows 退出码。"""
    configure_stdio()
    arg_list = list(sys.argv[1:] if argv is None else argv)
    hint_json = "--json" in arg_list
    parser = build_parser()

    try:
        args = parser.parse_args(arg_list)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else (0 if code is None else 1)
    except CLIUsageError as exc:
        return _emit_error(exc, json_output=hint_json)

    json_output = bool(getattr(args, "json_output", False))

    if bool(getattr(args, "show_version", False)):
        if json_output:
            emit_json({"ok": True, "version": __version__})
        else:
            print(f"handoff {__version__}")
        return 0

    handler = getattr(args, "handler", None)
    if handler is None:
        group_parser = getattr(args, "_group_parser", None)
        group_name = getattr(args, "_group_name", None)
        if group_parser is not None:
            if json_output:
                return _emit_error(
                    CLIUsageError(f"子命令组 '{group_name}' 缺少具体操作（运行 'handoff {group_name} --help' 查看）"),
                    json_output=True,
                )
            group_parser.print_help()
            return 2
        parser.print_help()
        return 0

    data_dir = _resolve_cli_data_dir(getattr(args, "data_dir", None))
    needs_ctx = bool(getattr(args, "needs_ctx", True))
    ctx: Any = None

    try:
        if needs_ctx:
            from hub.core.context import AppContext

            db_path = (data_dir / "vault.db") if data_dir is not None else None
            ctx = AppContext.build(db_path=db_path)
            return int(handler(ctx, args, json_output=json_output))
        return int(handler(None, args, json_output=json_output, data_dir=data_dir))
    except (HubError, CLIUsageError, ValueError, RuntimeError, OSError, KeyboardInterrupt) as exc:
        return _emit_error(exc, json_output=json_output)
    finally:
        if ctx is not None:
            ctx.db.dispose()


__all__ = ["main"]
