"""CLI 终端输出工具：UTF-8 编码配置、JSON 序列化、CJK 宽字符表格排版与无色模式兼容。"""

from __future__ import annotations

import getpass
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from typing import Any, Sequence, TextIO

from hub.core.errors import ValidationError

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

_CODES: dict[str, str] = {
    "bold": "1",
    "dim": "2",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "gray": "90",
}


def configure_stdio() -> None:
    """在 Windows 与其他终端上安全配置 UTF-8 输出，防止 CJK 字符触发编码异常。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue


def colors_enabled(stream: TextIO | None = None) -> bool:
    """仅当输出为交互式 TTY 且未设置 NO_COLOR / TERM=dumb 时启用 ANSI 颜色。"""
    if os.environ.get("NO_COLOR", "") != "":
        return False
    if os.environ.get("TERM", "").strip().lower() == "dumb":
        return False
    target = stream if stream is not None else sys.stdout
    if target is None:
        return False
    isatty = getattr(target, "isatty", None)
    try:
        return bool(callable(isatty) and isatty())
    except OSError:
        return False


def style(text: str, *names: str, stream: TextIO | None = None) -> str:
    """按需为文本包裹 ANSI 样式码；非 TTY 或禁用颜色时原样返回。"""
    if not names or not colors_enabled(stream):
        return text
    codes = [_CODES[n] for n in names if n in _CODES]
    if not codes:
        return text
    return f"\x1b[{';'.join(codes)}m{text}\x1b[0m"


def bold(text: str, *, stream: TextIO | None = None) -> str:
    return style(text, "bold", stream=stream)


def dim(text: str, *, stream: TextIO | None = None) -> str:
    return style(text, "dim", stream=stream)


def green(text: str, *, stream: TextIO | None = None) -> str:
    return style(text, "green", stream=stream)


def yellow(text: str, *, stream: TextIO | None = None) -> str:
    return style(text, "yellow", stream=stream)


def red(text: str, *, stream: TextIO | None = None) -> str:
    return style(text, "red", stream=stream)


def cyan(text: str, *, stream: TextIO | None = None) -> str:
    return style(text, "cyan", stream=stream)


def emit_json(payload: Any, *, stream: TextIO | None = None) -> None:
    """输出 UTF-8 格式化 JSON。"""
    target = stream if stream is not None else sys.stdout
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=target, flush=True)


def strip_ansi(text: str) -> str:
    """移除字符串中的 ANSI 控制序列。"""
    return _ANSI_RE.sub("", text)


def _char_display_width(ch: str) -> int:
    if not ch:
        return 0
    if unicodedata.combining(ch):
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Cc", "Cf"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    """计算字符串在终端中的真实显示宽度（正确计入 CJK 双宽字符并忽略 ANSI 转义）。"""
    clean = strip_ansi(text)
    return sum(_char_display_width(ch) for ch in clean)


def truncate_display(text: str, max_width: int, ellipsis: str = "...") -> str:
    """按终端显示宽度优雅截断文本，避免破坏 CJK 宽字符对齐。"""
    if max_width <= 0:
        return ""
    if display_width(text) <= max_width:
        return text
    plain = strip_ansi(text)
    ell = ellipsis if display_width(ellipsis) < max_width else ""
    limit = max_width - display_width(ell)
    out: list[str] = []
    used = 0
    for ch in plain:
        w = _char_display_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + ell


def pad_display(text: str, width: int, align: str = "left") -> str:
    """按终端显示宽度补齐空格，支持左对齐与右对齐。"""
    pad = max(0, width - display_width(text))
    if align == "right":
        return (" " * pad) + text
    return text + (" " * pad)


def _sanitize_cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    max_col_widths: Sequence[int | None] | None = None,
    alignments: Sequence[str] | None = None,
    default_max_width: int | None = 56,
    empty_message: str = "",
) -> str:
    """渲染支持 CJK 双宽对齐与优雅截断的纯文本表格。"""
    if not rows and empty_message:
        return empty_message

    col_count = len(headers)
    str_headers = [_sanitize_cell(h) for h in headers]
    str_rows = [
        [_sanitize_cell(row[i] if i < len(row) else "") for i in range(col_count)]
        for row in rows
    ]

    caps: list[int | None] = []
    for i in range(col_count):
        if max_col_widths is not None and i < len(max_col_widths):
            caps.append(max_col_widths[i])
        else:
            caps.append(default_max_width)

    aligns: list[str] = [
        (alignments[i] if alignments is not None and i < len(alignments) else "left")
        for i in range(col_count)
    ]

    trimmed_headers = [
        truncate_display(str_headers[i], caps[i]) if caps[i] is not None else str_headers[i]
        for i in range(col_count)
    ]
    trimmed_rows = [
        [
            truncate_display(row[i], caps[i]) if caps[i] is not None else row[i]
            for i in range(col_count)
        ]
        for row in str_rows
    ]

    widths = [display_width(trimmed_headers[i]) for i in range(col_count)]
    for row in trimmed_rows:
        for i in range(col_count):
            w = display_width(row[i])
            if w > widths[i]:
                widths[i] = w

    header_line = "  ".join(
        bold(pad_display(trimmed_headers[i], widths[i], aligns[i])) for i in range(col_count)
    )
    sep_line = dim("  ".join("-" * max(1, widths[i]) for i in range(col_count)))
    body_lines = [
        "  ".join(pad_display(row[i], widths[i], aligns[i]) for i in range(col_count))
        for row in trimmed_rows
    ]
    return "\n".join([header_line, sep_line, *body_lines])


def render_kv(pairs: Sequence[tuple[str, Any]], *, indent: int = 0) -> str:
    """渲染对齐的键值对详情块。"""
    if not pairs:
        return ""
    keys = [str(k) for k, _ in pairs]
    max_w = max(display_width(k) for k in keys)
    prefix = " " * indent
    lines: list[str] = []
    for k, v in pairs:
        val = "-" if (v is None or v == "") else str(v)
        lines.append(f"{prefix}{dim(pad_display(str(k), max_w))} : {val}")
    return "\n".join(lines)


def format_timestamp(ts: float | int | None, *, include_seconds: bool = True) -> str:
    """将 Unix 时间戳格式化为本地人类可读时间字符串。"""
    if not ts:
        return "-"
    try:
        val = float(ts)
    except (TypeError, ValueError):
        return "-"
    if val <= 0:
        return "-"
    fmt = "%Y-%m-%d %H:%M:%S" if include_seconds else "%Y-%m-%d %H:%M"
    try:
        return datetime.fromtimestamp(val).strftime(fmt)
    except (OSError, OverflowError, ValueError):
        return "-"


def confirm_action(prompt: str, *, default: bool = False) -> bool:
    """交互式确认高风险操作；遇到 EOF 时安全返回默认值。"""
    suffix = " [Y/n]: " if default else " [y/N]: "
    try:
        ans = input(prompt + suffix).strip().lower()
    except EOFError:
        return default
    if not ans:
        return default
    return ans in ("y", "yes")


def read_secret_input(
    prompt: str,
    *,
    env_var: str | None = None,
    from_stdin: bool = False,
    confirm_repeat: bool = False,
    confirm_prompt: str = "请再次输入以确认: ",
) -> str:
    """通过环境变量、标准输入或无回显 getpass 安全读取口令/密码。"""
    if env_var and from_stdin:
        raise ValidationError("不能同时使用环境变量与标准输入提供口令")
    if env_var:
        val = os.environ.get(env_var, "")
        if not val:
            raise ValidationError(f"环境变量 {env_var} 未设置或为空")
        return val
    if from_stdin:
        val = sys.stdin.readline().rstrip("\r\n")
        if not val:
            raise ValidationError("从标准输入读取的口令为空")
        return val
    try:
        first = getpass.getpass(prompt)
    except EOFError as exc:
        raise ValidationError(
            "无法从非交互式终端读取口令，请改用 --passphrase-env / --passphrase-stdin / --password-stdin"
        ) from exc
    if not first:
        raise ValidationError("输入内容不能为空")
    if confirm_repeat:
        try:
            second = getpass.getpass(confirm_prompt)
        except EOFError as exc:
            raise ValidationError(
                "无法从非交互式终端读取口令，请改用 --passphrase-env / --passphrase-stdin / --password-stdin"
            ) from exc
        if first != second:
            raise ValidationError("两次输入的内容不一致")
    return first
