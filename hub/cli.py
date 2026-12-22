"""CLI-first interface (`handoff`) for Handoff — Isolated Browser & AI Agent Bridge."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from hub import __version__
from hub.flclash import generate_flclash_override_js, generate_flclash_yaml_rules
from hub.launcher import BrowserLauncher, _query_cdp_version, build_agent_snippets, detect_browsers
from hub.mcp_server import redact_proxy_url
from hub.router import (
    is_router_registered,
    launch_test_picker,
    register_as_browser,
    unregister_as_browser,
)
import hub.store as _store_mod
from hub.store import BASE_DIR, DEFAULT_SETTINGS, VaultStore

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_TOKEN_META_RE = re.compile(r'<meta\s+name="handoff-token"\s+content="([^"]+)"', re.IGNORECASE)


def _resolve_account(store: VaultStore, query: str) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        raise SystemExit("Error: please specify an account label, email, or ID.")

    accounts = store.list_accounts()
    # 1. Exact ID match
    for acc in accounts:
        if acc["id"] == q:
            return acc
    # 2. Case-insensitive exact label or email match
    q_low = q.lower()
    for acc in accounts:
        if acc["label"].lower() == q_low or acc["email"].lower() == q_low:
            return acc
    # 3. Prefix match on ID or label
    matches = [acc for acc in accounts if acc["id"].startswith(q) or acc["label"].lower().startswith(q_low)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(f"{m['label']} ({m['id']})" for m in matches)
        raise SystemExit(f"Error: ambiguous account '{q}'. Matches: {names}")
    raise SystemExit(f"Error: account '{q}' not found. Run `handoff ls` to list accounts.")


def _probe_local_port(port: int, timeout: float = 0.25) -> bool:
    """Strictly read-only TCP check for whether a local port is listening (never mutates/starts)."""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _detect_brave_executable() -> str | None:
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
            os.path.join(local_app, r"BraveSoftware\Brave-Browser\Application\brave.exe") if local_app else "",
        ]
        for c in candidates:
            if c and Path(c).is_file():
                return str(Path(c))
    return shutil.which("brave") or shutil.which("brave-browser")


def collect_doctor_report(
    store: VaultStore,
    launcher: BrowserLauncher | None = None,
    *,
    port: int = 0,
    probe_port: bool = True,
) -> dict[str, Any]:
    """Build a strictly read-only, sanitized environment diagnostics report (shared by CLI & Web API)."""
    settings = store.get_settings()
    env_port = (os.environ.get("HANDOFF_PORT") or "").strip()
    try:
        resolved_port = int(port or env_port or settings.get("port", 18420) or 18420)
    except (TypeError, ValueError):
        resolved_port = 18420

    detected = detect_browsers()
    edge_exe = detected.get("edge")
    chrome_exe = detected.get("chrome")
    brave_exe = _detect_brave_executable()
    browsers = {
        "edge": str(edge_exe) if edge_exe else None,
        "chrome": str(chrome_exe) if chrome_exe else None,
        "brave": str(brave_exe) if brave_exe else None,
    }
    has_any_browser = any(browsers.values())

    node_exe = shutil.which("node")
    npx_exe = shutil.which("npx")
    pw_mcp_exe = shutil.which("playwright-mcp")
    playwright_mcp_ready = bool(pw_mcp_exe or (node_exe and npx_exe))

    data_dir = store.db_path.parent.resolve()
    accounts = store.list_accounts()
    proxy_profiles = store.list_proxy_profiles(include_raw_url=False)
    workspace_sets = store.list_workspace_sets()

    total_storage_mb = 0.0
    if launcher is not None:
        for acc in accounts:
            try:
                total_storage_mb += float(launcher.profile_size_mb(acc["id"]))
            except Exception:
                pass
    total_storage_mb = round(total_storage_mb, 1)

    port_listening = _probe_local_port(resolved_port) if probe_port else True

    return {
        "ok": has_any_browser and data_dir.is_dir(),
        "version": __version__,
        "python": {
            "version": platform.python_version(),
            "executable": sys.executable,
            "platform": platform.platform(),
        },
        "browsers": browsers,
        "playwright_mcp": {
            "available": playwright_mcp_ready,
            "node": node_exe,
            "npx": npx_exe,
            "playwright_mcp_bin": pw_mcp_exe,
        },
        "data_dir": {
            "path": str(data_dir),
            "exists": data_dir.is_dir(),
            "vault_db_exists": store.db_path.is_file(),
        },
        "inventory": {
            "accounts_count": len(accounts),
            "proxy_profiles_count": len(proxy_profiles),
            "workspace_sets_count": len(workspace_sets),
        },
        "storage": {
            "total_mb": total_storage_mb,
        },
        "service": {
            "port": resolved_port,
            "listening": port_listening,
            "url": f"http://127.0.0.1:{resolved_port}/",
        },
    }


def _cmd_doctor(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    report = collect_doctor_report(
        store,
        launcher=launcher,
        port=int(getattr(args, "port", 0) or 0),
        probe_port=True,
    )

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    browsers = report["browsers"]
    inv = report["inventory"]
    svc = report["service"]
    print(f"Handoff Doctor (v{__version__})")
    print("-" * 48)
    print(f"[Python]         {report['python']['version']} ({platform.system()})")
    print(f"[Edge]           {browsers['edge'] or '未检测到'}")
    print(f"[Chrome]         {browsers['chrome'] or '未检测到'}")
    print(f"[Brave]          {browsers['brave'] or '未检测到'}")
    print(f"[Playwright MCP] {'可用' if report['playwright_mcp']['available'] else '未检测到 Node/npx（MCP 网页操控需要 Node.js）'}")
    print(f"[数据目录]       {report['data_dir']['path']} ({'正常' if report['data_dir']['vault_db_exists'] else '待初始化'})")
    print(
        f"[本地资产]       {inv['accounts_count']} 个独立窗口 · "
        f"{inv['proxy_profiles_count']} 个代理预设 · {inv['workspace_sets_count']} 个情景组 · "
        f"存储 {report['storage']['total_mb']} MB"
    )
    print(
        f"[桌面服务端口]   127.0.0.1:{svc['port']} "
        f"({'运行中' if svc['listening'] else '未监听（可运行 handoff ui 启动）'})"
    )
    return 0


def _cmd_ls(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    accounts = store.list_accounts()
    running = set(launcher.running_ids())
    cdp_ports = launcher.running_cdp_ports()

    rows = []
    for acc in accounts:
        cport = cdp_ports.get(acc["id"])
        proxy = redact_proxy_url(launcher._resolve_proxy(acc) or "direct")
        rows.append(
            {
                "id": acc["id"],
                "label": acc["label"],
                "email": acc["email"],
                "tier": acc["tier"],
                "browser": acc["browser"],
                "running": acc["id"] in running,
                "cdp_port": cport,
                "cdp_http": f"http://127.0.0.1:{cport}" if cport else None,
                "proxy": proxy,
            }
        )

    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0

    if not rows:
        print("No profiles yet. Run `handoff login` to add an isolated browser profile.")
        return 0

    headers = ("ID", "LABEL", "EMAIL", "TIER", "BROWSER", "STATUS", "CDP", "PROXY")
    table = [
        (
            r["id"],
            r["label"],
            r["email"],
            r["tier"],
            r["browser"],
            "running" if r["running"] else "stopped",
            f":{r['cdp_port']}" if r["cdp_port"] else "-",
            r["proxy"],
        )
        for r in rows
    ]
    widths = [max(len(headers[i]), *(len(str(row[i])) for row in table)) for i in range(len(headers))]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print("  ".join("-" * w for w in widths))
    for row in table:
        print(fmt.format(*row))
    return 0


def _cmd_login(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    settings = store.get_settings()
    browser = args.browser or settings.get("default_browser", "edge")
    proxy_url = (args.proxy or "").strip()

    start_url = (getattr(args, "url", "") or "").strip()

    res = launcher.start_official_login(browser=browser, proxy_url=proxy_url, start_url=start_url)
    profile_id = res["profile_id"]
    print(f"Started pure isolated login ({res['browser']}, proxy: {redact_proxy_url(res['proxy'])}, profile: {profile_id})")
    print("Complete sign-in in the opened browser window.")
    print("Waiting for automatic account detection... (press Enter to save manually, Ctrl+C to cancel)")

    enter_pressed = threading.Event()

    def _wait_enter() -> None:
        try:
            sys.stdin.readline()
            enter_pressed.set()
        except Exception:
            pass

    if sys.stdin and not sys.stdin.closed:
        threading.Thread(target=_wait_enter, daemon=True).start()

    detected: dict[str, Any] = {}
    try:
        while not enter_pressed.is_set():
            detected = launcher.detect_signed_in_account(profile_id)
            if detected.get("detected"):
                print(f"Detected signed-in account: {detected['email']}")
                break
            time.sleep(1.5)
    except KeyboardInterrupt:
        print("\nCancelled. Cleaning up temporary profile...")
        launcher.delete_profile_dir(profile_id)
        return 130

    email = (detected.get("email") or "").strip()
    label = (args.label or detected.get("name") or (email.split("@")[0] if email else "Isolated Profile")).strip()
    tier = args.tier or ("hot" if len(store.list_accounts()) == 0 else "cold")
    acc = store.create_account(
        {
            "id": profile_id,
            "label": label,
            "email": email,
            "tier": tier,
            "browser": res["browser"],
            "proxy_url": proxy_url,
            "app_url": start_url or "https://mail.google.com",
            "notes": "Saved via `handoff login`",
        }
    )
    store.touch_launched(acc["id"])
    email_suffix = f" ({acc['email']})" if acc["email"] else ""
    print(f"Saved profile: {acc['label']}{email_suffix} [id={acc['id']}, tier={acc['tier']}]")
    return 0


def _same_dir_path(a: str | Path, b: str | Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except OSError:
        return False


def _delegate_launch_via_daemon(
    store: VaultStore,
    account_id: str,
    *,
    mode: str = "normal",
    enable_cdp: bool = False,
    minimize: bool | None = None,
    port: int = 0,
) -> dict[str, Any] | None:
    """Delegate browser launch to a running Handoff desktop daemon sharing the same data_dir.

    When Handoff.exe is already running, delegating via localhost HTTP IPC lets the long-lived
    desktop daemon host the browser's lifecycle so CLI shell exit / Windows Job Object teardown
    never kills the spawned browser. Returns None if no matching daemon is reachable.
    """
    settings = store.get_settings()
    env_port = (os.environ.get("HANDOFF_PORT") or "").strip()
    try:
        resolved_port = int(port or env_port or settings.get("port", 18420) or 18420)
    except (TypeError, ValueError):
        resolved_port = 18420

    base = f"http://127.0.0.1:{resolved_port}"
    try:
        with _NO_PROXY_OPENER.open(f"{base}/api/health", timeout=0.6) as resp:
            if resp.status != 200:
                return None
            health = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None

    if not isinstance(health, dict) or health.get("app") != "handoff":
        return None

    local_data_dir = store.db_path.parent.resolve()
    daemon_data_dir = health.get("data_dir")
    if daemon_data_dir:
        if not _same_dir_path(str(daemon_data_dir), local_data_dir):
            return None
    else:
        # Older daemon without data_dir in /api/health: only delegate for the default data dir.
        if not _same_dir_path(local_data_dir, _store_mod.DATA_DIR):
            return None

    try:
        with _NO_PROXY_OPENER.open(f"{base}/", timeout=1.5) as page_resp:
            html_body = page_resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return None

    m = _TOKEN_META_RE.search(html_body)
    if not m:
        return None
    token = m.group(1)

    payload: dict[str, Any] = {
        "mode": mode,
        "enable_cdp": bool(enable_cdp),
    }
    if minimize is False:
        payload["show"] = True
        payload["minimize"] = False
    elif minimize is True:
        payload["minimize"] = True

    req = urllib.request.Request(
        f"{base}/api/accounts/{account_id}/launch",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Handoff-Token": token,
        },
        method="POST",
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=15.0) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                if isinstance(data, dict):
                    data.setdefault("delegated", True)
                    return data
    except urllib.error.HTTPError as exc:
        err_msg = str(exc)
        try:
            body = json.loads(exc.read().decode("utf-8", errors="ignore"))
            if isinstance(body, dict) and body.get("error"):
                err_msg = str(body["error"])
        except (ValueError, OSError):
            err_msg = str(exc)
        if exc.code in (400, 404, 409, 502, 503):
            raise SystemExit(f"Error: {redact_proxy_url(err_msg)}")
        return None
    except Exception:
        return None
    return None


def _launch_account(
    store: VaultStore,
    launcher: BrowserLauncher,
    account_id: str,
    *,
    mode: str = "normal",
    enable_cdp: bool = False,
    minimize: bool | None = None,
) -> dict[str, Any]:
    delegated = _delegate_launch_via_daemon(
        store,
        account_id,
        mode=mode,
        enable_cdp=enable_cdp,
        minimize=minimize,
    )
    if delegated is not None:
        return delegated
    extra: dict[str, Any] = {}
    if minimize is not None:
        extra["minimize"] = minimize
    return launcher.launch(account_id, mode=mode, enable_cdp=enable_cdp, **extra)


def _cmd_up(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    acc = _resolve_account(store, args.target)
    mode = "app" if args.app else "normal"
    minimize = False if getattr(args, "show", False) else None
    res = _launch_account(
        store,
        launcher,
        acc["id"],
        mode=mode,
        enable_cdp=bool(args.cdp),
        minimize=minimize,
    )
    print(redact_proxy_url(res.get("message") or f"Launched {acc['label']} (pid={res.get('pid')})"))
    if res.get("cdp_http"):
        print(f"CDP HTTP: {res['cdp_http']}")
    if res.get("cdp_ws"):
        print(f"CDP WS:   {res['cdp_ws']}")
    return 0


def _cmd_down(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    acc = _resolve_account(store, args.target)
    res = launcher.stop(acc["id"])
    if res.get("stopped"):
        print(f"Stopped {acc['label']} ({acc['id']})")
    else:
        print(f"{acc['label']} ({acc['id']}) is not running")
    return 0


def _cmd_cdp(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    acc = _resolve_account(store, args.target)
    info = launcher.get_cdp_info(acc["id"], force=True)

    if info and info.get("ready"):
        if getattr(args, "show", False):
            _launch_account(store, launcher, acc["id"], mode="normal", enable_cdp=True, minimize=False)
        if args.ws:
            ws = str(info.get("cdp_ws") or "")
            if not ws:
                print(
                    f"Error: CDP WebSocket URL not ready yet on {info['cdp_http']}",
                    file=sys.stderr,
                )
                return 1
            print(ws)
        else:
            print(info["cdp_http"])
        return 0

    if not getattr(args, "start", False):
        print(
            f"Error: account '{acc['label']}' ({acc['id']}) is not running with live CDP. "
            f"Run `handoff-cli up {acc['id']} --cdp` first (or pass --start).",
            file=sys.stderr,
        )
        return 1

    minimize = False if getattr(args, "show", False) else None
    res = _launch_account(
        store,
        launcher,
        acc["id"],
        mode="normal",
        enable_cdp=True,
        minimize=minimize,
    )
    cdp_http = str(res.get("cdp_http") or "")
    cdp_ws = str(res.get("cdp_ws") or "")
    cdp_port = res.get("cdp_port")
    alive = bool(cdp_ws)
    if not alive and cdp_port:
        ver = _query_cdp_version(int(cdp_port), timeout=0.6)
        if ver is not None:
            alive = True
            cdp_ws = str(ver.get("webSocketDebuggerUrl") or "")

    if not alive or not cdp_http:
        print(
            f"Error: CDP endpoint for '{acc['label']}' ({acc['id']}) is not responding.",
            file=sys.stderr,
        )
        return 1

    if args.ws:
        if not cdp_ws:
            print(f"Error: CDP WebSocket URL not ready yet on {cdp_http}", file=sys.stderr)
            return 1
        print(cdp_ws)
    else:
        print(cdp_http)
    return 0


def _cmd_mcp(args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    acc = _resolve_account(store, args.target)
    res = _launch_account(store, launcher, acc["id"], mode="normal", enable_cdp=True)
    snippets = build_agent_snippets(res["cdp_http"], res.get("cdp_ws", ""), acc["label"])

    key_map = {
        "playwright-mcp": "playwright_mcp",
        "chrome-devtools-mcp": "chrome_devtools_mcp",
        "claude-code": "claude_code",
        "playwright-py": "playwright_py",
    }
    if args.client == "all":
        for name, key in key_map.items():
            print(f"# === {name} ===")
            print(snippets[key])
            print()
    else:
        print(snippets[key_map[args.client]])
    return 0


def _cmd_mcp_server(_args: argparse.Namespace, store: VaultStore, launcher: BrowserLauncher) -> int:
    from hub.mcp_server import run_mcp_server

    return int(run_mcp_server(store=store, launcher=launcher))


def _cmd_proxy(args: argparse.Namespace, store: VaultStore, _launcher: BrowserLauncher) -> int:
    settings = store.get_settings()
    group = settings.get("flclash_group_name", "Google-固定节点")
    node = settings.get("flclash_node_name", "美国-01")
    if args.format == "yaml":
        print(generate_flclash_yaml_rules(group))
    else:
        print(generate_flclash_override_js(group, node))
    return 0


CLI_SUBCOMMANDS = frozenset(
    {"ls", "login", "up", "down", "cdp", "mcp", "mcp-server", "proxy", "ui", "router", "doctor"}
)


def _cmd_ui(args: argparse.Namespace, _store: VaultStore, _launcher: BrowserLauncher) -> int:
    if getattr(sys, "frozen", False):
        gui_exe = BASE_DIR / ("Handoff.exe" if sys.platform == "win32" else "Handoff")
        target = gui_exe if gui_exe.exists() else Path(sys.executable).resolve()
        cmd = [str(target), "--port", str(args.port)]
    else:
        cmd = [sys.executable, str(BASE_DIR / "app.py"), "--port", str(args.port)]
    if args.no_browser:
        cmd.append("--no-browser")
    if args.no_tray:
        cmd.append("--no-tray")
    return subprocess.call(cmd)


def _extract_active_patterns(raw: str) -> list[str]:
    return [p.strip() for p in (raw or "").splitlines() if p.strip() and not p.strip().startswith("#")]


def _cmd_router(args: argparse.Namespace, store: VaultStore, _launcher: BrowserLauncher) -> int:
    if args.register:
        res = register_as_browser(open_settings=bool(args.open_settings))
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(res["message"])
            print(f"Command: {res['command']}")
        return 0
    if args.unregister:
        res = unregister_as_browser()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(res["message"])
        return 0
    if args.test:
        res = launch_test_picker()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(res["message"])
        return 0

    settings = store.get_settings()
    raw_patterns = settings.get("router_patterns", DEFAULT_SETTINGS["router_patterns"])
    updates: dict[str, Any] = {}
    added: list[str] = []
    skipped: list[str] = []
    removed: list[str] = []
    not_found: list[str] = []

    if args.add:
        existing_lines = [line.rstrip() for line in raw_patterns.splitlines()]
        existing_low = {p.lower() for p in _extract_active_patterns(raw_patterns)}
        for item in args.add:
            pat = item.strip()
            if not pat:
                continue
            if pat.lower() in existing_low:
                skipped.append(pat)
            else:
                existing_lines.append(pat)
                existing_low.add(pat.lower())
                added.append(pat)
        new_raw = "\n".join(line for line in existing_lines if line.strip())
        updates["router_patterns"] = new_raw
    elif args.remove:
        targets = [item.strip() for item in args.remove if item.strip()]
        target_lows = {t.lower() for t in targets}
        matched_lows: set[str] = set()
        kept_lines: list[str] = []
        for line in raw_patterns.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and stripped.lower() in target_lows:
                removed.append(stripped)
                matched_lows.add(stripped.lower())
                continue
            kept_lines.append(line.rstrip())
        not_found = [t for t in targets if t.lower() not in matched_lows]
        updates["router_patterns"] = "\n".join(kept_lines).strip()
    elif args.set:
        deduped: list[str] = []
        seen: set[str] = set()
        for item in args.set:
            pat = item.strip()
            if pat and pat.lower() not in seen:
                seen.add(pat.lower())
                deduped.append(pat)
        updates["router_patterns"] = "\n".join(deduped)
    elif args.reset_patterns:
        updates["router_patterns"] = DEFAULT_SETTINGS["router_patterns"]

    if args.fallback:
        updates["router_fallback_browser"] = args.fallback

    if updates:
        settings = store.update_settings(updates)

    reg = is_router_registered()
    fallback = settings.get("router_fallback_browser", "edge")
    patterns = _extract_active_patterns(settings.get("router_patterns", ""))
    payload: dict[str, Any] = {
        "router_registered": reg,
        "fallback_browser": fallback,
        "patterns": patterns,
    }
    if added or skipped:
        payload["added"] = added
        payload["skipped"] = skipped
    if removed or not_found:
        payload["removed"] = removed
        payload["not_found"] = not_found

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    if added:
        print(f"Added patterns:           {', '.join(added)}")
    if skipped:
        print(f"Already present:          {', '.join(skipped)}")
    if removed:
        print(f"Removed patterns:         {', '.join(removed)}")
    if not_found:
        print(f"Not found:                {', '.join(not_found)}")
    if args.set:
        print("Replaced router patterns.")
    if args.reset_patterns:
        print("Reset router patterns to defaults.")
    if args.fallback:
        print(f"Updated fallback browser: {fallback}")

    print(f"Router registered (HKCU): {'yes' if reg else 'no'}")
    print(f"Fallback browser:         {fallback}")
    print(f"Intercept patterns ({len(patterns)}):  {', '.join(patterns) if patterns else '(none)'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handoff",
        description="Handoff — You log in. Your AI agent drives. Isolated browser profiles & MCP/CDP bridge.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ls = sub.add_parser("ls", help="List isolated browser profiles and live status")
    p_ls.add_argument("--json", action="store_true", help="Output as JSON")
    p_ls.set_defaults(func=_cmd_ls)

    p_login = sub.add_parser("login", help="Add an isolated profile via clean browser login (no CDP flags)")
    p_login.add_argument("label", nargs="?", default="", help="Optional friendly profile label")
    p_login.add_argument("--url", default="", help="Optional initial login URL (e.g. https://github.com/login)")
    p_login.add_argument("--browser", choices=["edge", "chrome"], default="", help="Browser engine")
    p_login.add_argument("--proxy", default="", help="Custom proxy URL or 'direct'")
    p_login.add_argument("--tier", choices=["hot", "cold"], default="", help="Profile tier")
    p_login.set_defaults(func=_cmd_login)

    p_up = sub.add_parser("up", help="Launch an isolated browser profile")
    p_up.add_argument("target", help="Profile label, email, or ID")
    p_up.add_argument("--cdp", action="store_true", help="Enable localhost-only CDP remote debugging")
    p_up.add_argument(
        "--show",
        "--no-minimize",
        dest="show",
        action="store_true",
        help="Show the browser window in the foreground (do not minimize when --cdp is enabled)",
    )
    p_up.add_argument("--app", action="store_true", help="Launch in distraction-free App mode")
    p_up.set_defaults(func=_cmd_up)

    p_down = sub.add_parser("down", help="Stop a running isolated browser profile")
    p_down.add_argument("target", help="Profile label, email, or ID")
    p_down.set_defaults(func=_cmd_down)

    p_cdp = sub.add_parser(
        "cdp",
        help="Verify and print the live localhost CDP endpoint for a running profile (exits non-zero if stopped)",
    )
    p_cdp.add_argument("target", help="Profile label, email, or ID")
    p_cdp.add_argument("--ws", action="store_true", help="Print WebSocket debugger URL instead of HTTP")
    p_cdp.add_argument(
        "--start",
        action="store_true",
        help="Auto-launch the profile with CDP enabled if it is not currently running",
    )
    p_cdp.add_argument(
        "--show",
        "--no-minimize",
        dest="show",
        action="store_true",
        help="Show the browser window in the foreground when starting or reusing with CDP",
    )
    p_cdp.set_defaults(func=_cmd_cdp)

    p_mcp = sub.add_parser("mcp", help="Print ready-to-paste MCP / Playwright config for a profile")
    p_mcp.add_argument("target", help="Profile label, email, or ID")
    p_mcp.add_argument(
        "--client",
        choices=["playwright-mcp", "chrome-devtools-mcp", "claude-code", "playwright-py", "all"],
        default="playwright-mcp",
        help="Target AI Agent / MCP client format",
    )
    p_mcp.set_defaults(func=_cmd_mcp)

    p_mcp_srv = sub.add_parser("mcp-server", help="Run the unified stdio MCP JSON-RPC 2.0 server for all profiles")
    p_mcp_srv.set_defaults(func=_cmd_mcp_server)

    p_proxy = sub.add_parser("proxy", help="Generate fixed-node proxy routing rules")
    proxy_sub = p_proxy.add_subparsers(dest="proxy_target", required=True)
    p_flclash = proxy_sub.add_parser("flclash", help="Generate FlClash / Clash Meta override script or YAML rules")
    p_flclash.add_argument("--format", choices=["js", "yaml"], default="js", help="Rule format")
    p_flclash.set_defaults(func=_cmd_proxy)

    p_ui = sub.add_parser("ui", help="Launch the local Web UI & system tray dashboard")
    p_ui.add_argument("--port", type=int, default=18420, help="Localhost port (default: 18420)")
    p_ui.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab")
    p_ui.add_argument("--no-tray", action="store_true", help="Run foreground without system tray")
    p_ui.set_defaults(func=_cmd_ui)

    p_router = sub.add_parser("router", help="Manage Windows HKCU OAuth Default Browser Router")
    router_grp = p_router.add_mutually_exclusive_group()
    router_grp.add_argument("--status", action="store_true", help="Show router registration status and rules")
    router_grp.add_argument("--register", action="store_true", help="Register under HKCU as a Windows browser option")
    router_grp.add_argument("--unregister", action="store_true", help="Remove HKCU browser registration")
    router_grp.add_argument("--test", action="store_true", help="Preview the OAuth account picker popup")
    router_grp.add_argument(
        "--add",
        nargs="+",
        metavar="PATTERN",
        help="Append one or more URL match patterns (case-insensitive substring, deduplicated)",
    )
    router_grp.add_argument(
        "--remove",
        nargs="+",
        metavar="PATTERN",
        help="Remove one or more URL match patterns",
    )
    router_grp.add_argument(
        "--set",
        nargs="+",
        metavar="PATTERN",
        help="Replace all URL match patterns with the given list",
    )
    router_grp.add_argument(
        "--reset-patterns",
        action="store_true",
        help="Reset URL match patterns back to defaults",
    )
    p_router.add_argument(
        "--fallback",
        choices=["edge", "chrome"],
        default="",
        help="Set the everyday fallback browser for non-matching URLs",
    )
    p_router.add_argument("--open-settings", action="store_true", help="Open Windows Default Apps after --register")
    p_router.add_argument("--json", action="store_true", help="Output result as JSON")
    p_router.set_defaults(func=_cmd_router)

    p_doctor = sub.add_parser("doctor", help="Run read-only environment & setup diagnostics")
    p_doctor.add_argument("--port", type=int, default=0, help="Port to check read-only listening state (default: 18420)")
    p_doctor.add_argument("--json", action="store_true", help="Output diagnostics as JSON")
    p_doctor.set_defaults(func=_cmd_doctor)

    return parser


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _is_raw_mcp_stdio_invocation(argv: list[str] | None) -> bool:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] != "mcp-server":
        return False
    return not any(tok in ("-h", "--help") for tok in raw[1:])


def main(argv: list[str] | None = None) -> int:
    # Configure UTF-8 stdout/stderr BEFORE parse_args() so `--help` never emits garbled GBK
    # on CP65001 Windows terminals, while leaving raw binary stdio untouched for `mcp-server`.
    if not _is_raw_mcp_stdio_invocation(argv):
        _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    store = VaultStore()
    launcher = BrowserLauncher(store)
    return int(args.func(args, store, launcher))


if __name__ == "__main__":
    raise SystemExit(main())
