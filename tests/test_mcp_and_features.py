"""Unit & integration tests for Unified MCP Server, Windows packaging, and release workflow."""

from __future__ import annotations

import ast
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import build_exe
from hub.mcp_server import (
    MCPServer,
    TOOLS_SPEC,
    build_unified_mcp_snippets,
    run_mcp_server,
)
from hub.store import VaultStore


class _FakeLauncher:
    """In-memory stub for BrowserLauncher so MCP tests never spawn real browsers."""

    def __init__(self, store: VaultStore, cdp_port: int | None = None) -> None:
        self.store = store
        self._running: set[str] = set()
        self._cdp_ports: dict[str, int] = {}
        self._fixed_cdp_port = cdp_port
        self.launch_calls: list[dict[str, Any]] = []
        self.stop_calls: list[str] = []

    def running_ids(self) -> list[str]:
        return sorted(self._running)

    def running_cdp_ports(self, force: bool = False) -> dict[str, int]:
        return dict(self._cdp_ports)

    def _resolve_proxy(self, account: dict[str, Any]) -> str:
        custom = (account.get("proxy_url") or "").strip()
        if custom.lower() == "direct":
            return ""
        return custom or "http://127.0.0.1:7890"

    def get_cdp_info(self, account_id: str, force: bool = False) -> dict[str, Any] | None:
        port = self._cdp_ports.get(account_id)
        if not port:
            return None
        return {
            "cdp_port": port,
            "cdp_http": f"http://127.0.0.1:{port}",
            "cdp_ws": f"ws://127.0.0.1:{port}/devtools/browser/fake",
            "browser": "FakeChrome/1.0",
            "ready": True,
        }

    def launch(
        self,
        account_id: str,
        mode: str = "normal",
        target_url: str | None = None,
        enable_cdp: bool = False,
    ) -> dict[str, Any]:
        self.launch_calls.append(
            {
                "account_id": account_id,
                "mode": mode,
                "target_url": target_url,
                "enable_cdp": enable_cdp,
            }
        )
        reused = account_id in self._running
        self._running.add(account_id)
        acc = self.store.get_account(account_id)
        proxy = self._resolve_proxy(acc or {}) or "直连"
        res: dict[str, Any] = {
            "account_id": account_id,
            "pid": 12345,
            "mode": mode,
            "reused": reused,
            "proxy": proxy,
            "message": "Fake launch ok",
        }
        if enable_cdp:
            port = self._fixed_cdp_port or 19299
            self._cdp_ports[account_id] = port
            res.update(
                {
                    "cdp_port": port,
                    "cdp_http": f"http://127.0.0.1:{port}",
                    "cdp_ws": f"ws://127.0.0.1:{port}/devtools/browser/fake",
                }
            )
        return res

    def stop(self, account_id: str) -> dict[str, Any]:
        self.stop_calls.append(account_id)
        was_running = account_id in self._running
        self._running.discard(account_id)
        self._cdp_ports.pop(account_id, None)
        return {"ok": True, "stopped": was_running, "account_id": account_id}


class _FakeCDPHandler(BaseHTTPRequestHandler):
    tabs_payload = [
        {"id": "tab-1", "type": "page", "title": "Gmail", "url": "https://mail.google.com/"},
        {"id": "sw-1", "type": "service_worker", "title": "SW", "url": "https://mail.google.com/sw.js"},
        {"id": "tab-2", "type": "page", "title": "Google AI Studio", "url": "https://aistudio.google.com/"},
    ]

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/json/list":
            body = json.dumps(self.tabs_payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_PUT(self) -> None:
        if self.path.startswith("/json/new?"):
            from urllib.parse import unquote

            url = unquote(self.path.split("?", 1)[1])
            body = json.dumps({"id": "tab-new", "type": "page", "title": "New Tab", "url": url}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class TestMCPServer(unittest.TestCase):
    def _send_stdio(self, store: VaultStore, launcher: Any, messages: list[Any]) -> list[dict[str, Any]]:
        lines = [m if isinstance(m, str) else json.dumps(m) for m in messages]
        stdin = io.StringIO("\n".join(lines) + "\n")
        stdout = io.StringIO()
        rc = run_mcp_server(store=store, launcher=launcher, stdin=stdin, stdout=stdout)
        self.assertEqual(rc, 0)
        return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]

    def test_jsonrpc_handshake_ping_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = VaultStore(db_path=Path(tmp) / "vault.db")
            launcher = _FakeLauncher(store)
            responses = self._send_stdio(
                store,
                launcher,
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                    "{not-valid-json",
                    {"jsonrpc": "2.0", "id": 3, "method": "nonexistent/method"},
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
                ],
            )
            # notifications/initialized must NOT emit a response -> 5 responses total
            self.assertEqual(len(responses), 5)

            # 1. initialize
            self.assertEqual(responses[0]["id"], 1)
            self.assertEqual(responses[0]["result"]["protocolVersion"], "2024-11-05")
            self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "handoff-browser")
            self.assertIn("tools", responses[0]["result"]["capabilities"])

            # 2. ping
            self.assertEqual(responses[1]["id"], 2)
            self.assertEqual(responses[1]["result"], {})

            # 3. parse error
            self.assertEqual(responses[2]["error"]["code"], -32700)

            # 4. method not found
            self.assertEqual(responses[3]["id"], 3)
            self.assertEqual(responses[3]["error"]["code"], -32601)

            # 5. tools/list
            self.assertEqual(responses[4]["id"], 4)
            tools = responses[4]["result"]["tools"]
            tool_names = [t["name"] for t in tools]
            self.assertEqual(
                tool_names,
                [
                    "list_accounts",
                    "open_account",
                    "stop_account",
                    "list_tabs",
                    "open_url_in_account",
                    "get_totp",
                ],
            )
            for tool in tools:
                self.assertIn("description", tool)
                self.assertIn("inputSchema", tool)

    def test_list_accounts_and_get_totp_never_leak_secrets(self) -> None:
        raw_secret = "JBSWY3DPEHPK3PXP"
        raw_password = "SuperSecretPassword!999"
        with tempfile.TemporaryDirectory() as tmp:
            store = VaultStore(db_path=Path(tmp) / "vault.db")
            acc1 = store.create_account(
                {
                    "label": "WorkMain",
                    "email": "work@gmail.com",
                    "tier": "hot",
                    "browser": "edge",
                    "proxy_url": "http://127.0.0.1:17891",
                    "password": raw_password,
                    "totp_secret": raw_secret,
                }
            )
            acc2 = store.create_account(
                {
                    "label": "ColdBackup",
                    "email": "backup@gmail.com",
                    "tier": "cold",
                    "browser": "chrome",
                }
            )
            launcher = _FakeLauncher(store)
            launcher._running.add(acc1["id"])
            launcher._cdp_ports[acc1["id"]] = 19225

            responses = self._send_stdio(
                store,
                launcher,
                [
                    {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "list_accounts", "arguments": {}}},
                    {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "get_totp", "arguments": {"account": "WorkMain"}}},
                    {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "get_totp", "arguments": {"account": acc2["email"]}}},
                    {"jsonrpc": "2.0", "id": 13, "method": "tools/call", "params": {"name": "get_totp", "arguments": {"account": "does-not-exist"}}},
                ],
            )

            # Verify raw secrets NEVER appear anywhere in serialized output
            all_text = json.dumps(responses)
            self.assertNotIn(raw_secret, all_text)
            self.assertNotIn(raw_password, all_text)

            # list_accounts
            res_list = responses[0]["result"]
            self.assertFalse(res_list["isError"])
            payload = json.loads(res_list["content"][0]["text"])
            self.assertEqual(payload["count"], 2)
            by_label = {a["label"]: a for a in payload["accounts"]}
            self.assertTrue(by_label["WorkMain"]["running"])
            self.assertEqual(by_label["WorkMain"]["cdp_port"], 19225)
            self.assertEqual(by_label["WorkMain"]["proxy"], "http://127.0.0.1:17891")
            self.assertFalse(by_label["ColdBackup"]["running"])
            self.assertIsNone(by_label["ColdBackup"]["cdp_port"])

            # get_totp on WorkMain
            res_totp = responses[1]["result"]
            self.assertFalse(res_totp["isError"])
            totp_data = json.loads(res_totp["content"][0]["text"])
            self.assertEqual(len(totp_data["code"]), 6)
            self.assertTrue(totp_data["code"].isdigit())
            self.assertGreaterEqual(totp_data["remaining"], 1)
            self.assertLessEqual(totp_data["remaining"], 30)
            self.assertNotIn("totp_secret", totp_data)
            self.assertNotIn("password", totp_data)

            # get_totp on account without TOTP -> isError=True
            self.assertTrue(responses[2]["result"]["isError"])
            # get_totp on missing account -> isError=True
            self.assertTrue(responses[3]["result"]["isError"])

    def test_open_stop_list_tabs_and_open_url(self) -> None:
        cdp_server = HTTPServer(("127.0.0.1", 0), _FakeCDPHandler)
        cdp_port = cdp_server.server_address[1]
        thread = threading.Thread(target=cdp_server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = VaultStore(db_path=Path(tmp) / "vault.db")
                acc = store.create_account({"label": "AgentOne", "email": "agent1@gmail.com"})
                launcher = _FakeLauncher(store, cdp_port=cdp_port)
                mcp = MCPServer(store=store, launcher=launcher)

                # open_account
                opened = mcp.call_tool("open_account", {"account": "agent1@gmail.com", "enable_cdp": True})
                self.assertEqual(opened["cdp_port"], cdp_port)
                self.assertEqual(opened["cdp_http"], f"http://127.0.0.1:{cdp_port}")
                self.assertTrue(opened["cdp_ws"].startswith("ws://127.0.0.1:"))

                # list_tabs (should filter out service_worker and return only 2 page tabs)
                tabs_res = mcp.call_tool("list_tabs", {"account": "AgentOne"})
                self.assertEqual(len(tabs_res["tabs"]), 2)
                self.assertEqual(tabs_res["tabs"][0]["id"], "tab-1")
                self.assertEqual(tabs_res["tabs"][0]["title"], "Gmail")
                self.assertEqual(tabs_res["tabs"][1]["url"], "https://aistudio.google.com/")

                # open_url_in_account while CDP is active -> uses /json/new
                url_res = mcp.call_tool("open_url_in_account", {"account": acc["id"], "url": "https://gemini.google.com/"})
                self.assertEqual(url_res["method"], "cdp_new_tab")
                self.assertEqual(url_res["tab"]["url"], "https://gemini.google.com/")

                # stop_account
                stopped = mcp.call_tool("stop_account", {"account": "AgentOne"})
                self.assertTrue(stopped["stopped"])
                self.assertEqual(launcher.stop_calls, [acc["id"]])

                # open_url_in_account when stopped -> falls back to launch(target_url=..., enable_cdp=True)
                url_res2 = mcp.call_tool("open_url_in_account", {"account": "AgentOne", "url": "https://drive.google.com/"})
                self.assertEqual(url_res2["method"], "launch")
                self.assertEqual(launcher.launch_calls[-1]["target_url"], "https://drive.google.com/")
                self.assertTrue(launcher.launch_calls[-1]["enable_cdp"])

                # reject non-http(s) URL
                with self.assertRaises(ValueError):
                    mcp.call_tool("open_url_in_account", {"account": "AgentOne", "url": "javascript:alert(1)"})
        finally:
            cdp_server.shutdown()
            cdp_server.server_close()

    def test_mcp_module_subprocess_stdio(self) -> None:
        payload = (
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            + "\n"
        )
        proc = subprocess.run(
            [sys.executable, "-m", "hub.mcp_server"],
            input=payload,
            capture_output=True,
            text=True,
            cwd=str(ROOT_DIR),
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "handoff-browser")
        self.assertEqual(len(lines[1]["result"]["tools"]), 6)

    def test_build_unified_mcp_snippets(self) -> None:
        s1 = build_unified_mcp_snippets("handoff")
        self.assertEqual(s1["server_name"], "handoff")
        self.assertEqual(s1["command"], "handoff")
        self.assertEqual(s1["args"], ["mcp-server"])
        self.assertEqual(s1["claude_code"], "claude mcp add handoff -- handoff mcp-server")
        self.assertEqual(len(s1["tools"]), len(TOOLS_SPEC))

        cursor_obj = json.loads(s1["cursor_json"])
        ag_obj = json.loads(s1["antigravity_json"])
        self.assertEqual(cursor_obj["mcpServers"]["handoff"]["command"], "handoff")
        self.assertEqual(cursor_obj["mcpServers"]["handoff"]["args"], ["mcp-server"])
        self.assertEqual(ag_obj, cursor_obj)

        # Paths with spaces should be quoted in claude_code CLI command
        s2 = build_unified_mcp_snippets(r"C:\Program Files\Handoff\handoff.exe")
        self.assertIn('"C:\\Program Files\\Handoff\\handoff.exe"', s2["claude_code"])


class TestPackagingAndReleaseWorkflow(unittest.TestCase):
    def test_pyinstaller_spec_exists_and_is_valid_python(self) -> None:
        spec_path = ROOT_DIR / "Handoff.spec"
        self.assertTrue(spec_path.exists(), "Handoff.spec is missing")
        content = spec_path.read_text(encoding="utf-8")
        # Must parse as valid Python AST
        ast.parse(content, filename=str(spec_path))
        for expected in ("app.py", "web", "app.ico", "Handoff", "console=False", "pystray", "PIL", "webview", "cryptography"):
            self.assertIn(expected, content)

    def test_build_exe_helper_commands_and_zip(self) -> None:
        spec_cmd = build_exe.build_pyinstaller_command(use_spec=True, clean=True)
        self.assertIn("--clean", spec_cmd)
        self.assertTrue(any(arg.endswith("Handoff.spec") for arg in spec_cmd))

        direct_cmd = build_exe.build_pyinstaller_command(use_spec=False, clean=False)
        for flag in ("--onedir", "--windowed", "--name", "Handoff", "--add-data"):
            self.assertIn(flag, direct_cmd)
        for pkg in ("pystray", "PIL", "webview", "cryptography"):
            self.assertIn(pkg, direct_cmd)

        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "Handoff"
            bundle.mkdir()
            (bundle / "Handoff.exe").write_bytes(b"MZ-fake-exe")
            (bundle / "web").mkdir()
            (bundle / "web" / "index.html").write_text("<h1>Handoff</h1>", encoding="utf-8")

            zip_path = build_exe.create_release_zip(bundle, Path(tmp) / "out.zip")
            self.assertTrue(zip_path.exists())
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("Handoff/Handoff.exe", names)
                self.assertIn("Handoff/web/index.html", names)

    def test_github_release_workflow_exists_and_is_valid(self) -> None:
        wf_path = ROOT_DIR / ".github" / "workflows" / "release.yml"
        self.assertTrue(wf_path.exists(), ".github/workflows/release.yml is missing")
        content = wf_path.read_text(encoding="utf-8")

        for required in (
            "workflow_dispatch:",
            '"v*"',
            "windows-latest",
            "unittest",
            "build_exe.py",
            "Handoff-windows-x64.zip",
            "softprops/action-gh-release",
            "contents: write",
        ):
            self.assertIn(required, content)

        # If PyYAML is available in the environment, validate full YAML syntax as well
        try:
            import yaml  # type: ignore[import-not-found]

            parsed = yaml.safe_load(content)
            self.assertIsInstance(parsed, dict)
            self.assertIn("jobs", parsed)
            self.assertIn("build-windows", parsed["jobs"])
        except ImportError:
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
