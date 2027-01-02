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

    def test_all_core_tools_registered(self) -> None:
        self.assertEqual(len(CORE_TOOLS_SPEC), 21)
        names = {t["name"] for t in CORE_TOOLS_SPEC}
        for required in (
            "create_account",
            "update_account",
            "delete_account",
            "batch_update_accounts",
            "manage_tags",
            "list_proxy_profiles",
            "save_proxy_profile",
            "delete_proxy_profile",
            "list_workspace_sets",
            "save_workspace_set",
            "delete_workspace_set",
        ):
            self.assertIn(required, names)
        server, _svc = create_mcp_server(self.ctx)
        self.assertEqual(server.name, "handoff-browser")
        self.assertTrue(server.instructions)
        for keyword in ("request_login", "complete_login", "get_playbooks"):
            self.assertIn(keyword, server.instructions or "")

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
        res_guard = asyncio.run(self.service.execute_tool("update_account", {"account": "work1", "ai_readonly": True}))
        self.assertTrue(res_guard.is_error)

    def test_create_update_delete_account_and_guardrails(self) -> None:
        # 创建账号正常路径
        r_create = asyncio.run(
            self.service.execute_tool(
                "create_account",
                {
                    "label": "Personal",
                    "email": "me@example.com",
                    "app_url": "https://x.com",
                    "tags": ["social", "daily"],
                    "quick_urls": [{"label": "Home", "url": "https://x.com/home"}],
                },
            )
        )
        self.assertFalse(r_create.is_error)
        created = json.loads(r_create.content[0].text)["account"]
        self.assertEqual(created["label"], "Personal")
        self.assertEqual(created["tags"], ["social", "daily"])

        # 拒绝通过 create_account 写入敏感字段或护栏字段
        r_bad_sec = asyncio.run(
            self.service.execute_tool("create_account", {"label": "Bad1", "password": "secret"})
        )
        self.assertTrue(r_bad_sec.is_error)
        r_bad_guard = asyncio.run(
            self.service.execute_tool("create_account", {"label": "Bad2", "ai_paused": True})
        )
        self.assertTrue(r_bad_guard.is_error)

        # 只读账号禁止删除
        self.ctx.ai_guard.set_account_guard(created["id"], ai_readonly=True)
        r_del_blocked = asyncio.run(self.service.execute_tool("delete_account", {"account": created["id"]}))
        self.assertTrue(r_del_blocked.is_error)
        self.assertIsNotNone(self.ctx.accounts.get_account(created["id"]))

        # 解除只读后允许删除
        self.ctx.ai_guard.set_account_guard(created["id"], ai_readonly=False)
        r_del_ok = asyncio.run(self.service.execute_tool("delete_account", {"account": "Personal"}))
        self.assertFalse(r_del_ok.is_error)
        self.assertIsNone(self.ctx.accounts.get_account(created["id"]))

    def test_batch_update_and_manage_tags_enforce_guardrails(self) -> None:
        acc2 = self.ctx.accounts.create_account({"id": "dev2", "label": "Dev", "email": "dev@example.com"})
        # 批量加标签（支持名称/ID 混传）
        r_batch = asyncio.run(
            self.service.execute_tool(
                "batch_update_accounts",
                {"accounts": ["Work", acc2["id"]], "action": "add_tag", "value": "team"},
            )
        )
        self.assertFalse(r_batch.is_error)
        self.assertEqual(json.loads(r_batch.content[0].text)["updated"], 2)

        # 禁止通过 batch_update_accounts 修改护栏开关
        r_forbid = asyncio.run(
            self.service.execute_tool(
                "batch_update_accounts",
                {"accounts": ["work1"], "action": "set_ai_paused", "value": False},
            )
        )
        self.assertTrue(r_forbid.is_error)

        # 目标中包含只读账号时，批量更新与全局标签修改均必须拦截
        self.ctx.ai_guard.set_account_guard("work1", ai_readonly=True)
        r_batch_ro = asyncio.run(
            self.service.execute_tool(
                "batch_update_accounts",
                {"accounts": ["work1", "dev2"], "action": "pin"},
            )
        )
        self.assertTrue(r_batch_ro.is_error)
        r_tag_ro = asyncio.run(
            self.service.execute_tool("manage_tags", {"action": "rename", "tag": "team", "new_tag": "core"})
        )
        self.assertTrue(r_tag_ro.is_error)

        # 解除只读后，重命名和删除标签生效
        self.ctx.ai_guard.set_account_guard("work1", ai_readonly=False)
        r_rename = asyncio.run(
            self.service.execute_tool("manage_tags", {"action": "rename", "tag": "team", "new_tag": "core"})
        )
        self.assertFalse(r_rename.is_error)
        self.assertEqual(json.loads(r_rename.content[0].text)["updated"], 2)
        self.assertIn("core", self.ctx.accounts.get_account("work1")["tags"])

        r_del_tag = asyncio.run(
            self.service.execute_tool("manage_tags", {"action": "delete", "tag": "core"})
        )
        self.assertFalse(r_del_tag.is_error)
        self.assertNotIn("core", self.ctx.accounts.get_account("work1")["tags"])

    def test_proxy_profiles_and_workspace_sets_via_mcp(self) -> None:
        # 代理预设增查改删（且敏感密码脱敏）
        r_save_p = asyncio.run(
            self.service.execute_tool(
                "save_proxy_profile",
                {"name": "JP Node", "proxy_url": "http://user:topsecret@127.0.0.1:7890", "note": "tokyo"},
            )
        )
        self.assertFalse(r_save_p.is_error)
        self.assertNotIn("topsecret", r_save_p.content[0].text)
        prof = json.loads(r_save_p.content[0].text)["profile"]

        r_list_p = asyncio.run(self.service.execute_tool("list_proxy_profiles", {}))
        self.assertFalse(r_list_p.is_error)
        self.assertEqual(len(json.loads(r_list_p.content[0].text)["profiles"]), 1)

        # 绑定到账号后删除代理预设
        r_bind = asyncio.run(
            self.service.execute_tool("update_account", {"account": "work1", "proxy_profile_id": prof["id"]})
        )
        self.assertFalse(r_bind.is_error)
        self.assertEqual(self.ctx.accounts.get_account("work1")["proxy_profile_id"], prof["id"])

        r_del_p = asyncio.run(self.service.execute_tool("delete_proxy_profile", {"profile_id": prof["id"]}))
        self.assertFalse(r_del_p.is_error)
        self.assertEqual(self.ctx.accounts.get_account("work1")["proxy_profile_id"], "")
        r_del_missing = asyncio.run(self.service.execute_tool("delete_proxy_profile", {"profile_id": "nonexistent"}))
        self.assertTrue(r_del_missing.is_error)

        # 情景工作区增查删（支持按名称解析账号 ID）
        r_save_ws = asyncio.run(
            self.service.execute_tool(
                "save_workspace_set",
                {"name": "Daily Work", "accounts": ["Work"], "color": "#22c55e"},
            )
        )
        self.assertFalse(r_save_ws.is_error)
        ws = json.loads(r_save_ws.content[0].text)["workspace_set"]
        self.assertEqual(ws["account_ids"], ["work1"])

        r_list_ws = asyncio.run(self.service.execute_tool("list_workspace_sets", {}))
        self.assertFalse(r_list_ws.is_error)
        self.assertEqual(len(json.loads(r_list_ws.content[0].text)["workspace_sets"]), 1)

        r_del_ws = asyncio.run(self.service.execute_tool("delete_workspace_set", {"set_id": ws["id"]}))
        self.assertFalse(r_del_ws.is_error)
        r_del_ws_missing = asyncio.run(self.service.execute_tool("delete_workspace_set", {"set_id": "missing"}))
        self.assertTrue(r_del_ws_missing.is_error)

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

    def test_browser_take_screenshot_prefers_native_cdp_and_falls_back_for_element(self) -> None:
        import struct
        from unittest.mock import AsyncMock
        from hub.mcp.cdp_screenshot import _build_ws_text_frame, _read_ws_message

        # 1) 验证 RFC 6455 大帧（>65KB，64-bit length）解码正确
        big_payload = b'{"id":1,"result":{"data":"' + (b"A" * 70000) + b'"}}'
        server_frame = bytes([0x81, 127]) + struct.pack("!Q", len(big_payload)) + big_payload

        async def _decode_big_frame() -> tuple[int, bytes]:
            reader = asyncio.StreamReader()
            reader.feed_data(server_frame)
            reader.feed_eof()
            return await _read_ws_message(reader)

        opcode, decoded = asyncio.run(_decode_big_frame())
        self.assertEqual(opcode, 0x1)
        self.assertEqual(decoded, big_payload)
        self.assertTrue(len(_build_ws_text_frame('{"id":1}')) > 8)

        # 2) 常规视口截图走原生 CDP 直连，不调用 PlaywrightMCPPool
        fake_shot = {
            "data": "iVBORw0KGgo=",
            "mime_type": "image/png",
            "format": "png",
            "page_url": "http://localhost:18181/#/app/ai",
            "saved_path": "",
            "full_page": False,
        }
        with (
            patch.object(self.ctx.browser, "launch", return_value={"ok": True, "cdp_http": "http://127.0.0.1:9222"}),
            patch("hub.mcp.server.capture_cdp_screenshot", new=AsyncMock(return_value=fake_shot)) as mock_cdp_shot,
            patch.object(self.service.pool, "call") as mock_pool_call,
        ):
            res = asyncio.run(self.service.execute_tool("browser_take_screenshot", {"account": "work1"}))
            self.assertFalse(res.is_error)
            mock_cdp_shot.assert_called_once()
            mock_pool_call.assert_not_called()
            img_blocks = [c for c in res.content if getattr(c, "type", None) == "image"]
            self.assertEqual(len(img_blocks), 1)
            self.assertEqual(img_blocks[0].data, "iVBORw0KGgo=")

        # 3) 指定 element/ref 时回退到 PlaywrightMCPPool
        async def _fake_pool_call(*_a, **_kw):
            return {"content": [{"type": "text", "text": "element ok"}], "isError": False}

        with (
            patch.object(self.ctx.browser, "launch", return_value={"ok": True, "cdp_http": "http://127.0.0.1:9222"}),
            patch("hub.mcp.server.capture_cdp_screenshot") as mock_cdp_shot,
            patch.object(self.service.pool, "call", side_effect=_fake_pool_call) as mock_pool_call,
        ):
            res_el = asyncio.run(
                self.service.execute_tool("browser_take_screenshot", {"account": "work1", "element": "btn", "ref": "e12"})
            )
            self.assertFalse(res_el.is_error)
            mock_cdp_shot.assert_not_called()
            mock_pool_call.assert_called_once()

    def test_cdp_fast_cache_skips_redundant_launch_and_retries_on_stale(self) -> None:
        from hub.mcp.server import MCP_SERVER_INSTRUCTIONS

        self.assertIn("browser_evaluate", MCP_SERVER_INSTRUCTIONS)
        calls = {"count": 0}

        async def _ok_pool_call(*_a, **_kw):
            calls["count"] += 1
            return {"content": [{"type": "text", "text": "ok"}], "isError": False}

        with (
            patch.object(self.ctx.browser, "launch", return_value={"ok": True, "cdp_http": "http://127.0.0.1:9222"}) as mock_launch,
            patch.object(self.service.pool, "has_live_worker", return_value=True),
            patch.object(self.service.pool, "call", side_effect=_ok_pool_call),
        ):
            r1 = asyncio.run(self.service.execute_tool("browser_click", {"account": "work1", "ref": "e1"}))
            r2 = asyncio.run(self.service.execute_tool("browser_click", {"account": "work1", "ref": "e2"}))
            self.assertFalse(r1.is_error)
            self.assertFalse(r2.is_error)
            # 第二次连续交互命中短时缓存，不再重复调用 browser.launch()
            self.assertEqual(mock_launch.call_count, 1)
            self.assertEqual(calls["count"], 2)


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

    def test_resolve_mcp_launch_spec_prefers_sibling_script_in_non_frozen_env(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) Windows uv tool / pip 环境：Scripts/python.exe 同级存在 handoff-mcp.exe
            if os.name == "nt":
                win_bin = root / "uv_tool" / "Scripts"
                win_bin.mkdir(parents=True)
                win_py = win_bin / "python.exe"
                win_mcp = win_bin / "handoff-mcp.exe"
                win_py.write_bytes(b"py")
                win_mcp.write_bytes(b"mcp")
                cmd_w, args_w = resolve_mcp_launch_spec(frozen=False, executable=str(win_py))
                self.assertEqual(Path(cmd_w).resolve(), win_mcp.resolve())
                self.assertEqual(args_w, [])

            # 2) 无扩展名 console script（macOS / Linux uv tool / pipx 布局）：bin/python 同级存在 handoff-mcp
            posix_bin = root / "pipx_env" / "bin"
            posix_bin.mkdir(parents=True)
            posix_py = posix_bin / "python"
            posix_mcp = posix_bin / "handoff-mcp"
            posix_py.write_bytes(b"py")
            posix_mcp.write_bytes(b"mcp")
            cmd_p, args_p = resolve_mcp_launch_spec(frozen=False, executable=str(posix_py))
            self.assertEqual(Path(cmd_p).resolve(), posix_mcp.resolve())
            self.assertEqual(args_p, [])

            # 3) 纯源码运行环境（同级无 handoff-mcp 脚本）-> 回退至 python -m hub.mcp
            src_bin = root / "raw_py"
            src_bin.mkdir(parents=True)
            src_py = src_bin / "python"
            src_py.write_bytes(b"py")
            cmd_s, args_s = resolve_mcp_launch_spec(frozen=False, executable=str(src_py))
            self.assertEqual(Path(cmd_s).resolve(), src_py.resolve())
            self.assertEqual(args_s, ["-m", "hub.mcp"])

    def test_install_mcp_config_without_skill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            appdata = Path(tmp) / "appdata"
            res = install_mcp_config_for_client(
                "antigravity_json",
                command_override="C:\\App\\handoff-mcp.exe",
                home_dir=home,
                appdata_dir=appdata,
            )
            self.assertTrue(res["ok"])
            cfg = json.loads((home / ".gemini" / "antigravity" / "mcp_config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg["mcpServers"]["handoff"]["command"], "C:\\App\\handoff-mcp.exe")
            self.assertEqual(cfg["mcpServers"]["handoff"]["args"], [])
            self.assertFalse((home / ".gemini" / "antigravity" / "skills" / "handoff" / "SKILL.md").exists())
            with self.assertRaises(ValueError) as ctx_err:
                install_mcp_config_for_client("cursor_json", home_dir=home, appdata_dir=appdata)
            self.assertIn("install-mcp --prompt", str(ctx_err.exception))

    def test_snippets_and_packaging_clean_of_cli(self) -> None:
        snips = build_unified_mcp_snippets(command_override="handoff-mcp.exe")
        self.assertEqual(snips["auto_install_clients"], ["antigravity_json"])
        self.assertIn("handoff-mcp.exe", snips["antigravity_json"])
        self.assertIn("【一、项目说明】", snips["ai_prompt"])
        self.assertIn("【二、本机 MCP 启动信息】", snips["ai_prompt"])
        self.assertIn("【三、MCP 与功能说明】", snips["ai_prompt"])
        self.assertIn("handoff-mcp.exe", snips["ai_prompt"])
        self.assertNotIn("mcp-server", snips["ai_prompt"])
        spec_text = Path("installer/Handoff.spec").read_text(encoding="utf-8")
        self.assertIn("handoff-mcp", spec_text)
        self.assertNotIn("handoff-cli", spec_text)
        iss_text = Path("installer/Handoff.iss").read_text(encoding="utf-8")
        self.assertNotIn("addtopath", iss_text)
        self.assertIn("[InstallDelete]", iss_text)
        self.assertIn('Name: "{app}\\handoff-cli.exe"', iss_text)
        self.assertIn('Name: "{app}\\skills"', iss_text)

    def test_cleanup_legacy_v1_artifacts_removes_skills_and_migrates_cli_configs(self) -> None:
        from hub.mcp.installer import cleanup_legacy_v1_artifacts

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            appdata = Path(tmp) / "appdata"
            # 1) 模拟 v1.0.0 残留的 Skill 目录
            legacy_skill_a = home / ".agents" / "skills" / "handoff"
            legacy_skill_b = home / ".gemini" / "antigravity" / "skills" / "handoff"
            legacy_skill_a.mkdir(parents=True)
            legacy_skill_b.mkdir(parents=True)
            (legacy_skill_a / "SKILL.md").write_text("# legacy", encoding="utf-8")
            (legacy_skill_b / "SKILL.md").write_text("# legacy", encoding="utf-8")

            # 2) 模拟旧版指向 handoff-cli.exe mcp-server 的客户端配置
            cursor_cfg = home / ".cursor" / "mcp.json"
            cursor_cfg.parent.mkdir(parents=True)
            cursor_cfg.write_text(
                json.dumps({"mcpServers": {"handoff": {"command": "C:\\Old\\handoff-cli.exe", "args": ["mcp-server"]}}}),
                encoding="utf-8",
            )
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                '[mcp_servers.handoff]\ncommand = "C:\\\\Old\\\\handoff-cli.exe"\nargs = ["mcp-server"]\n',
                encoding="utf-8",
            )
            # 模拟同时存在 .gemini/config 与 .gemini/antigravity 两套 Antigravity 配置
            (home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
            agy_alt = home / ".gemini" / "antigravity" / "mcp_config.json"
            agy_alt.parent.mkdir(parents=True, exist_ok=True)
            agy_alt.write_text(
                json.dumps({"mcpServers": {"handoff": {"command": "C:\\Old\\handoff-cli.exe", "args": ["mcp-server"]}}}),
                encoding="utf-8",
            )

            # 3) 模拟便携版覆盖解压后程序目录中残留的 handoff-cli.exe 与 skills/handoff/SKILL.md
            app_dir = Path(tmp) / "portable_app"
            (app_dir / "skills" / "handoff").mkdir(parents=True)
            (app_dir / "handoff-mcp.exe").write_bytes(b"v2")
            (app_dir / "handoff-cli.exe").write_bytes(b"v1")
            (app_dir / "skills" / "handoff" / "SKILL.md").write_text("# legacy", encoding="utf-8")

            res = cleanup_legacy_v1_artifacts(
                command_override="C:\\App\\handoff-mcp.exe",
                home_dir=home,
                appdata_dir=appdata,
                app_dir=app_dir,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["removed_app_files"]), 2)
            self.assertFalse((app_dir / "handoff-cli.exe").exists())
            self.assertFalse((app_dir / "skills").exists())
            self.assertTrue((app_dir / "handoff-mcp.exe").exists())
            self.assertEqual(len(res["removed_skills"]), 2)
            self.assertFalse(legacy_skill_a.exists())
            self.assertFalse(legacy_skill_b.exists())
            self.assertIn("cursor_json", res["migrated_clients"])
            self.assertIn("codex_toml", res["migrated_clients"])
            new_cursor = json.loads(cursor_cfg.read_text(encoding="utf-8"))
            self.assertEqual(new_cursor["mcpServers"]["handoff"]["command"], "C:\\App\\handoff-mcp.exe")
            self.assertEqual(new_cursor["mcpServers"]["handoff"]["args"], [])
            new_agy_alt = json.loads(agy_alt.read_text(encoding="utf-8"))
            self.assertEqual(new_agy_alt["mcpServers"]["handoff"]["command"], "C:\\App\\handoff-mcp.exe")
            self.assertEqual(new_agy_alt["mcpServers"]["handoff"]["args"], [])
            # 未曾配置的客户端不应被凭空创建
            self.assertFalse((home / ".claude.json").exists())


if __name__ == "__main__":
    unittest.main()
