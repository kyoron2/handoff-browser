"""Handoff 独立跨平台 CLI 应用入口（console script: ``handoff = hub.cli:main``）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from hub import __version__
from hub.browser.proxy import redact_proxy_url
from hub.cli.output import configure_stdio, dim, emit_json, red
from hub.cli.parser import CLIUsageError, build_parser
from hub.core.errors import GuardrailBlockedError, HubError, NotFoundError, ValidationError

_USAGE_HINT = "提示：运行 'handoff --help' 查看完整用法"


def _is_loaded_exception(exc: BaseException, module_name: str, class_name: str) -> bool:
    """在不触发延迟模块导入的前提下判断异常是否属于已加载模块中的特定类型。"""
    mod = sys.modules.get(module_name)
    if mod is None:
        return False
    cls = getattr(mod, class_name, None)
    return isinstance(cls, type) and isinstance(exc, cls)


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
    if isinstance(exc, (ValueError, EOFError)):
        return 2, "validation_error"
    if isinstance(exc, KeyboardInterrupt):
        return 1, "interrupted"
    if isinstance(exc, ImportError):
        return 1, "missing_dependency"
    if _is_loaded_exception(exc, "httpx", "HTTPError"):
        return 1, "network_error"
    if _is_loaded_exception(exc, "sqlite3", "Error") or _is_loaded_exception(
        exc, "sqlalchemy.exc", "SQLAlchemyError"
    ):
        return 1, "database_error"
    return 1, "runtime_error"


def _emit_error(exc: BaseException, *, json_output: bool) -> int:
    exit_code, code = _classify_error(exc)
    if isinstance(exc, KeyboardInterrupt):
        raw_msg = "操作已被用户中断"
    elif isinstance(exc, EOFError) and not str(exc).strip():
        raw_msg = "标准输入已结束，无法读取所需内容"
    else:
        raw_msg = str(exc)
    safe_msg = redact_proxy_url(raw_msg or exc.__class__.__name__)
    if json_output:
        emit_json({"ok": False, "error": safe_msg, "code": code})
    else:
        print(red(f"错误 [{code}]: {safe_msg}", stream=sys.stderr), file=sys.stderr)
        if isinstance(exc, CLIUsageError):
            print(dim(_USAGE_HINT, stream=sys.stderr), file=sys.stderr)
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
    except (CLIUsageError, Exception) as exc:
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
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else (0 if code is None else 1)
    except (KeyboardInterrupt, Exception) as exc:
        return _emit_error(exc, json_output=json_output)
    finally:
        if ctx is not None:
            ctx.db.dispose()


__all__ = ["main"]
