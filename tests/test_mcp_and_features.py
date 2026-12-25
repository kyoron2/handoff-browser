"""MCP 2.x 统一门禁、客户端配置安装、Playwright 池与打包规范回归测试套件。"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hub.core.app_factory import AppContext
from hub.core.crypto import generate_totp
from hub.mcp.installer import (
    build_unified_mcp_snippets,
    install_mcp_config_for_client,
    install_skill_locally,
    resolve_mcp_launch_spec,
)
from hub.mcp.playwright_pool import inject_account_param
from hub.mcp.server import CORE_TOOLS_SPEC, HandoffMCPService, create_mcp_server


class MCPGuardrailAndCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ctx = AppContext.build(db_path=Path(self._tmp.name) / "vault.db")
        self.service = HandoffMCPService(self.ctx)
        self.acc = self.ctx.accounts.create_account(
            {
                "id": "work1",
                "label": "Work",
                "email": "work@example.com",
                "app_url": "https://github.com/org",
                "totp_secret": "JBSWY3DPEHPK3PXP",
                "password": "super-secret-password",
            }
        )

    def tearDown(self) -> None:
        self.service.pool.close_all()
        self.ctx.db.dispose()
        self._tmp.cleanup()

    def test_all_11_core_tools_registered(self) -> None:
        self.assertEqual(len(CORE_TOOLS_SPEC), 11)
        server, _svc = create_mcp_server(self.ctx)
        self.assertEqual(server.name, "handoff-browser")

    def test_core_tools_enforce_global_pause_and_audit(self) -> None:
        self.ctx.ai_guard.set_global_paused(True)
        # list_accounts 在急停下仍允许查询，以便 AI 感知全局状态。
        r_list = asyncio.run(self.service.execute_tool("list_accounts", {}))
        self.assertFalse(r_list.is_error)
        data = json.loads(r_list.content[0].text)
        self.assertTrue(data["global_ai_paused"])

        # 原生工具（如 get_totp / open_url_in_account / update_account）必须被统一门禁拦截！
        for tool, args in (
            ("get_totp", {"account": "work1"}),
            ("open_url_in_account", {"account": "work1", "url": "https://github.com"}),
            ("update_account", {"account": "work1", "label": "Hacked"}),
            ("stop_account", {"account": "work1"}),
        ):
            res = asyncio.run(self.service.execute_tool(tool, args))
            self.assertTrue(res.is_error, f"{tool} 应当被全局急停拦截")

        events = self.ctx.ai_guard.list_audit_events(limit=20)
        blocked = [e for e in events if e["status"] == "blocked"]
        self.assertGreaterEqual(len(blocked), 4)

    def test_readonly_mode_blocks_mutating_core_and_browser_tabs_close(self) -> None:
        self.ctx.ai_guard.set_account_guard("work1", ai_readonly=True, ai_allowed_domains="github.com")
        # 写操作原生工具被拦截
        res_upd = asyncio.run(self.service.execute_tool("update_account", {"account": "work1", "label": "Nope"}))
        self.assertTrue(res_upd.is_error)
        # 只读模式下 browser_tabs close 必须被拦截
        res_tab = asyncio.run(self.service.execute_tool("browser_tabs", {"account": "work1", "action": "close"}))
        self.assertTrue(res_tab.is_error)
        # 域名白名单拦截非 github.com
        res_nav = asyncio.run(self.service.execute_tool("open_url_in_account", {"account": "work1", "url": "https://evil.example"}))
        self.assertTrue(res_nav.is_error)

    def test_update_account_blocks_sensitive_fields(self) -> None:
        res = asyncio.run(self.service.execute_tool("update_account", {"account": "work1", "password": "hacked"}))
        self.assertTrue(res.is_error)
        self.assertEqual(self.ctx.accounts.get_account_secrets("work1")["password"], "super-secret-password")

    def test_get_totp_returns_code_never_secret(self) -> None:
        res = asyncio.run(self.service.execute_tool("get_totp", {"account": "Work"}))
        self.assertFalse(res.is_error)
        text = res.content[0].text
        self.assertNotIn("JBSWY3DPEHPK3PXP", text)
        parsed = json.loads(text)
        expected = generate_totp("JBSWY3DPEHPK3PXP")["code"]
        self.assertEqual(parsed["code"], expected)

    def test_save_and_get_playbook_protect_verified(self) -> None:
        user_pb = self.ctx.playbooks.save(
            name="Release Flow",
            description="verified",
            content="step 1",
            account_id="work1",
            site="github.com",
            source="user",
        )
        self.assertEqual(user_pb["status"], "verified")
        res = asyncio.run(
            self.service.execute_tool(
                "save_playbook",
                {
                    "account": "work1",
                    "name": "Release Flow",
                    "description": "agent edit",
                    "content": "step 1 modified",
                    "site": "github.com",
                },
            )
        )
        self.assertFalse(res.is_error)
        saved = json.loads(res.content[0].text)["playbook"]
        self.assertEqual(saved["status"], "draft")
        self.assertTrue(saved.get("forked_as_draft"))
        # 原已验证手册完好无损。
        orig = self.ctx.playbooks.get("github.com", user_pb["slug"])
        assert orig is not None
        self.assertEqual(orig["content"], "step 1")

    def test_inject_account_param(self) -> None:
        raw = {"name": "browser_click", "inputSchema": {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]}}
        injected = inject_account_param(raw)
        self.assertIn("account", injected["inputSchema"]["properties"])
        self.assertEqual(injected["inputSchema"]["required"][0], "account")


class InstallerAndPackagingTests(unittest.TestCase):
    def test_resolve_mcp_launch_spec_prefers_handoff_mcp_exe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp)
            gui_exe = app_dir / "Handoff.exe"
            mcp_exe = app_dir / "handoff-mcp.exe"
            gui_exe.write_bytes(b"gui")
            mcp_exe.write_bytes(b"mcp")
            with patch("hub.mcp.installer.os.name", "nt"):
                cmd, args = resolve_mcp_launch_spec(frozen=True, executable=str(gui_exe))
            self.assertEqual(Path(cmd), mcp_exe.resolve())
            self.assertEqual(args, [])

        cmd_src, args_src = resolve_mcp_launch_spec(frozen=False, executable="/usr/bin/python3")
        self.assertEqual(args_src, ["-m", "hub.mcp"])
        self.assertTrue(cmd_src)

    def test_install_mcp_config_and_skill_locally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            appdata = Path(tmp) / "appdata"
            res = install_mcp_config_for_client(
                "cursor_json",
                command_override="C:\\App\\handoff-mcp.exe",
                home_dir=home,
                appdata_dir=appdata,
                include_skill=True,
            )
            self.assertTrue(res["ok"])
            cfg = json.loads((home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["mcpServers"]["handoff"]["command"], "C:\\App\\handoff-mcp.exe")
            self.assertEqual(cfg["mcpServers"]["handoff"]["args"], [])
            self.assertTrue((home / ".cursor" / "skills" / "handoff" / "SKILL.md").is_file())

            # 校验 SKILL.md 不再包含旧 CLI 命令
            skill_text = (home / ".cursor" / "skills" / "handoff" / "SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("handoff-cli", skill_text)

            sk = install_skill_locally(home_dir=home)
            self.assertEqual(sk["count"], 5)

    def test_snippets_and_packaging_clean_of_cli(self) -> None:
        snips = build_unified_mcp_snippets(command_override="handoff-mcp.exe")
        self.assertNotIn("mcp-server", snips["claude_code"])
        spec_text = Path("installer/Handoff.spec").read_text(encoding="utf-8")
        self.assertIn("handoff-mcp", spec_text)
        self.assertNotIn("handoff-cli", spec_text)
        iss_text = Path("installer/Handoff.iss").read_text(encoding="utf-8")
        self.assertNotIn("addtopath", iss_text)
        self.assertNotIn("handoff-cli", iss_text)


if __name__ == "__main__":
    unittest.main()
