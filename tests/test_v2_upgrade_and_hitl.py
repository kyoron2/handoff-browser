"""Handoff v2 真 Bug 修复、前后端契约全量对齐、多 Tab CDP 截图与 HITL 高危审批实时测试套。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from hub.browser.driver import BrowserDriver
from hub.core.app_factory import AppContext, create_app
from hub.core.errors import ConflictError
from hub.mcp.cdp_screenshot import select_active_page_target
from hub.mcp.server import HandoffMCPService, _extract_active_tab_hint


class BrowserBugFixesTests(unittest.TestCase):
    """核验手动无 CDP 冲突识别、_EMAIL_RE 捕获组与 direct 代理映射。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ctx = AppContext.build(db_path=self.root / "vault.db")
        self.acc = self.ctx.accounts.create_account(
            {"id": "acc_win1", "label": "WorkWin", "email": "work@example.com", "browser": "edge"}
        )

    def tearDown(self) -> None:
        self.ctx.db.dispose()
        self._tmp.cleanup()

    def test_manual_no_cdp_conflict_fails_fast_without_dead_port_and_supports_restart(self) -> None:
        driver = self.ctx.browser.driver
        profiles_dir = self.ctx.db.profiles_dir
        fake_edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

        # 1) 已有手动无 CDP 窗口运行：开启 CDP 不传 restart_if_no_cdp 时应立即报 MANUAL_WINDOW_NO_CDP（绝不空等 6s / 不缓存死端口）
        t0 = time.monotonic()
        with (
            patch("hub.browser.driver.detect_browsers", return_value={"edge": fake_edge, "chrome": None}),
            patch.object(driver, "_scan", return_value=({"acc_win1": {5555}}, {})),
            patch("hub.browser.driver._spawn_detached") as mock_spawn,
        ):
            with self.assertRaises(ConflictError) as ctx_err:
                driver.launch_window(
                    profiles_dir=profiles_dir,
                    account=self.acc,
                    effective_proxy="",
                    raw_proxy_setting="",
                    enable_cdp=True,
                    restart_if_no_cdp=False,
                )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.0, "手动无 CDP 冲突不应空等 SingletonLock 6s")
        self.assertEqual(ctx_err.exception.error_code, "MANUAL_WINDOW_NO_CDP")
        self.assertTrue(ctx_err.exception.extra.get("can_restart_for_cdp"))
        mock_spawn.assert_not_called()
        self.assertNotIn("acc_win1", driver._cdp_ports)

        # 2) 传入 restart_if_no_cdp=True 时：优雅停止旧窗口并重拉 CDP，成功返回 cdp_ready
        fake_proc = MagicMock()
        fake_proc.pid = 8899
        fake_proc.poll.return_value = None
        scan_calls = {"n": 0}

        def _scan_side_effect(*_a, **_kw):
            scan_calls["n"] += 1
            if scan_calls["n"] == 1:
                return ({"acc_win1": {5555}}, {})
            return ({}, {})

        with (
            patch("hub.browser.driver.detect_browsers", return_value={"edge": fake_edge, "chrome": None}),
            patch.object(driver, "_scan", side_effect=_scan_side_effect),
            patch.object(driver, "stop", return_value={"ok": True, "stopped": True}) as mock_stop,
            patch("hub.browser.driver._spawn_detached", return_value=fake_proc) as mock_spawn2,
            patch("hub.browser.driver.query_cdp_version", return_value={"webSocketDebuggerUrl": "ws://127.0.0.1:19222/devtools/browser/ok"}),
            patch("hub.browser.driver.pick_free_cdp_port", return_value=19222),
            patch("hub.browser.driver.time.sleep"),
        ):
            res = driver.launch_window(
                profiles_dir=profiles_dir,
                account=self.acc,
                effective_proxy="",
                raw_proxy_setting="",
                enable_cdp=True,
                restart_if_no_cdp=True,
            )
        mock_stop.assert_called_once_with(profiles_dir, "acc_win1")
        mock_spawn2.assert_called_once()
        self.assertTrue(res["restarted_for_cdp"])
        self.assertTrue(res["cdp_ready"])
        self.assertEqual(res["cdp_port"], 19222)
        self.assertEqual(res["window_mode"], "cdp_ready")

        # 3) 检测到死 CDP 端口（cmdline 有端口但 /json/version 不可达）：立即报 CDP_PORT_STALE 并清缓存
        driver._cdp_ports["acc_win1"] = 19222
        with (
            patch("hub.browser.driver.detect_browsers", return_value={"edge": fake_edge, "chrome": None}),
            patch.object(driver, "_scan", return_value=({"acc_win1": {8899}}, {"acc_win1": 19222})),
            patch("hub.browser.driver.query_cdp_version", return_value=None),
        ):
            with self.assertRaises(ConflictError) as stale_err:
                driver.launch_window(
                    profiles_dir=profiles_dir,
                    account=self.acc,
                    effective_proxy="",
                    raw_proxy_setting="",
                    enable_cdp=True,
                )
        self.assertEqual(stale_err.exception.error_code, "CDP_PORT_STALE")
        self.assertNotIn("acc_win1", driver._cdp_ports)

    def test_email_regex_capture_group_in_history_detection(self) -> None:
        driver = BrowserDriver()
        profiles_dir = self.root / "profiles_email"
        default_dir = profiles_dir / "hist_acc" / "Default"
        default_dir.mkdir(parents=True)
        hist_db = default_dir / "History"
        conn = sqlite3.connect(str(hist_db))
        conn.execute("CREATE TABLE urls (url TEXT, title TEXT, last_visit_time INTEGER)")
        conn.execute(
            "INSERT INTO urls VALUES (?, ?, ?)",
            ("https://mail.google.com/mail/u/0/#inbox", "收件箱 (3) - alice.dev@example.com - Gmail", 1000),
        )
        conn.commit()
        conn.close()

        with patch.object(driver, "running_ids", return_value=[]):
            res = driver.detect_signed_in_account(profiles_dir, "hist_acc")
        self.assertTrue(res["detected"])
        self.assertEqual(res["email"], "alice.dev@example.com")
        self.assertTrue(res["has_session"])

    def test_direct_proxy_preset_maps_to_no_proxy_server(self) -> None:
        prof = self.ctx.accounts.save_proxy_profile({"name": "DirectMode", "proxy_url": "direct"})
        self.ctx.accounts.update_account(self.acc["id"], {"proxy_url": "", "proxy_profile_id": prof["id"]})
        captured: list[list[str]] = []
        fake_edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

        def _fake_spawn(args: list[str], *, minimized: bool = False):
            captured.append(list(args))
            proc = MagicMock()
            proc.pid = 7777
            proc.poll.return_value = None
            return proc

        with (
            patch("hub.browser.driver.detect_browsers", return_value={"edge": fake_edge, "chrome": None}),
            patch("hub.browser.driver._spawn_detached", side_effect=_fake_spawn),
            patch.object(self.ctx.browser.driver, "_scan", return_value=({}, {})),
        ):
            self.ctx.browser.launch(self.acc["id"], enable_cdp=False, allow_delegate=False)
            self.ctx.browser.start_official_login(profile_id="clean_direct", browser="edge", proxy_url="direct", start_url="about:blank")

        self.assertEqual(len(captured), 2)
        for argv in captured:
            self.assertIn("--no-proxy-server", argv)
            self.assertFalse(any("--proxy-server=direct" in a.lower() for a in argv), f"发现非法 --proxy-server=direct: {argv}")


class MultiTabCdpAndDomainGuardTests(unittest.TestCase):
    """核验多 Tab 活跃页截图对齐与 request_login/complete_login 域名白名单。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ctx = AppContext.build(db_path=Path(self._tmp.name) / "vault.db")
        self.service = HandoffMCPService(self.ctx)
        self.acc = self.ctx.accounts.create_account(
            {
                "id": "gh_acc",
                "label": "GitHubOnly",
                "app_url": "https://github.com/org",
                "ai_allowed_domains": "github.com",
            }
        )

    def tearDown(self) -> None:
        self.service.pool.close_all()
        self.ctx.db.dispose()
        self._tmp.cleanup()

    def test_request_login_and_complete_login_enforce_domain_whitelist(self) -> None:
        res_req = asyncio.run(
            self.service.execute_tool("request_login", {"account": "gh_acc", "url": "https://evil.example/login"})
        )
        self.assertTrue(res_req.is_error)
        self.assertIn("白名单", res_req.content[0].text)

        res_comp = asyncio.run(
            self.service.execute_tool("complete_login", {"account": "gh_acc", "url": "https://evil.example/app"})
        )
        self.assertTrue(res_comp.is_error)
        self.assertIn("白名单", res_comp.content[0].text)

        # 白名单内域名放行通过护栏校验
        with (
            patch.object(self.ctx.browser, "stop", return_value={"ok": True}),
            patch.object(self.ctx.browser, "start_official_login", return_value={"profile_id": "gh_acc", "pid": 123}),
        ):
            res_ok = asyncio.run(
                self.service.execute_tool("request_login", {"account": "gh_acc", "url": "https://github.com/login"})
            )
        self.assertFalse(res_ok.is_error)

        # update_account 修改 app_url 越界必须拦截
        res_upd = asyncio.run(
            self.service.execute_tool("update_account", {"account": "gh_acc", "app_url": "https://evil.example"})
        )
        self.assertTrue(res_upd.is_error)

        # 账号绑定代理预设且处于暂停/只读时，save_proxy_profile / delete_proxy_profile 不得越权修改其代理
        prof = self.ctx.accounts.save_proxy_profile({"name": "LockedProxy", "proxy_url": "http://127.0.0.1:7890"})
        self.ctx.accounts.update_account("gh_acc", {"proxy_profile_id": prof["id"]})
        self.ctx.ai_guard.set_account_guard("gh_acc", ai_paused=True)
        res_mod_p = asyncio.run(
            self.service.execute_tool(
                "save_proxy_profile",
                {"id": prof["id"], "name": "LockedProxy", "proxy_url": "http://127.0.0.1:9999"},
            )
        )
        self.assertTrue(res_mod_p.is_error)
        res_del_p = asyncio.run(
            self.service.execute_tool("delete_proxy_profile", {"profile_id": prof["id"]})
        )
        self.assertTrue(res_del_p.is_error)

    def test_multitab_cdp_screenshot_target_selection_and_hint_tracking(self) -> None:
        pages = [
            {"id": "t0", "type": "page", "url": "about:blank", "title": "New Tab", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/page/t0"},
            {"id": "t1", "type": "page", "url": "https://github.com/org", "title": "Org", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/page/t1"},
            {"id": "t2", "type": "page", "url": "https://github.com/org/pulls", "title": "Pull Requests", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/page/t2"},
        ]

        # 1) 按 preferred_url 精准匹配第 3 个标签页（含 fragment 归一化）
        with patch("hub.mcp.cdp_screenshot._list_page_targets", return_value=pages):
            chosen = asyncio.run(
                select_active_page_target("http://127.0.0.1:9222", preferred_url="https://github.com/org/pulls#top")
            )
        self.assertEqual(chosen["id"], "t2")

        # 2) 无提示时并发探测焦点/可见态，选中真正活跃的 t2 而非盲选 t0
        async def _fake_probe(ws_url: str, timeout: float = 1.2):
            return (True, True) if ws_url.endswith("/t2") else (False, False)

        with (
            patch("hub.mcp.cdp_screenshot._list_page_targets", return_value=pages),
            patch("hub.mcp.cdp_screenshot._probe_page_activity", side_effect=_fake_probe),
        ):
            chosen2 = asyncio.run(select_active_page_target("http://127.0.0.1:9222"))
        self.assertEqual(chosen2["id"], "t2")

        # 3) 解析 @playwright/mcp 返回文本中的当前活跃标签页并透传给 capture_cdp_screenshot
        hint = _extract_active_tab_hint(
            [{"type": "text", "text": "### Open tabs\n- 0: [Org](https://github.com/org)\n- 1: (current) [Pull Requests](https://github.com/org/pulls)"}]
        )
        self.assertEqual(hint["url"], "https://github.com/org/pulls")
        self.assertEqual(hint["title"], "Pull Requests")

        self.service._active_tab_hints["gh_acc"] = hint
        fake_shot = {
            "data": "iVBORw0KGgo=",
            "mime_type": "image/png",
            "format": "png",
            "page_url": "https://github.com/org/pulls",
            "page_title": "Pull Requests",
            "target_id": "t2",
            "saved_path": "",
            "full_page": False,
        }
        with (
            patch.object(self.ctx.browser, "launch", return_value={"ok": True, "cdp_http": "http://127.0.0.1:9222", "cdp_ready": True}),
            patch("hub.mcp.server.capture_cdp_screenshot", new=AsyncMock(return_value=fake_shot)) as mock_shot,
        ):
            res = asyncio.run(self.service.execute_tool("browser_take_screenshot", {"account": "gh_acc"}))
        self.assertFalse(res.is_error)
        self.assertEqual(mock_shot.call_args.kwargs["preferred_url"], "https://github.com/org/pulls")
        self.assertEqual(mock_shot.call_args.kwargs["preferred_title"], "Pull Requests")


class V2FrontendBackendContractTests(unittest.TestCase):
    """全量核验前端所需 v2 API 路由、鉴权、参数别名与返回字段契约。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.ctx = AppContext.build(db_path=self.tmp_path / "vault.db")
        self.app = create_app(ctx=self.ctx)
        self.client = TestClient(self.app)
        self.headers = {"X-Handoff-Token": self.ctx.api_token}

    def tearDown(self) -> None:
        self.ctx.db.dispose()
        self._tmp.cleanup()

    def test_state_contract_totp_playbooks_size_autostart_datadir_mcp_hitl(self) -> None:
        acc = self.ctx.accounts.create_account(
            {
                "id": "state_acc",
                "label": "StateAcc",
                "email": "s@example.com",
                "totp_secret": "JBSWY3DPEHPK3PXP",
                "password": "secret-pw",
                "app_url": "https://github.com",
            }
        )
        self.ctx.playbooks.save(name="PB1", description="d", content="step 1", account_id=acc["id"], site="github.com")
        r = self.client.get("/api/state", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIsInstance(data["data_dir"], str)
        self.assertIn("data_dir_custom", data)
        self.assertIn("autostart", data)
        self.assertIn("autostart_enabled", data)
        self.assertIn("running_count", data)
        self.assertIn("mcp_runtime", data)
        self.assertIn("hitl_pending_count", data)
        self.assertIn("sync_configured", data)

        acc_item = data["accounts"][0]
        self.assertEqual(acc_item["playbooks_count"], 1)
        self.assertIn("size_mb", acc_item)
        self.assertIn("profile_size_mb", acc_item)
        self.assertIn("window_mode", acc_item)
        self.assertIsNotNone(acc_item["totp"])
        self.assertEqual(len(str(acc_item["totp"]["code"])), 6)
        self.assertNotIn("JBSWY3DPEHPK3PXP", json.dumps(data))

    def test_account_card_actions_routes_and_delete_wipe(self) -> None:
        acc = self.ctx.accounts.create_account(
            {
                "id": "card1",
                "label": "CardOne",
                "email": "c@example.com",
                "password": "pw1",
                "totp_secret": "JBSWY3DPEHPK3PXP",
            }
        )
        # 1) copy secret / totp
        with patch("hub.accounts.router.copy_secret_to_clipboard") as mock_clip:
            r_copy = self.client.post("/api/accounts/card1/copy", headers=self.headers, json={"field": "totp"})
        self.assertEqual(r_copy.status_code, 200)
        self.assertIn("clear_after_sec", r_copy.json())
        mock_clip.assert_called_once()

        # 2) test-proxy & proxy-profile test & proxy detect
        r_tp = self.client.post("/api/accounts/card1/test-proxy", headers=self.headers, json={})
        self.assertEqual(r_tp.status_code, 200)
        self.assertEqual(r_tp.json()["mode"], "direct")

        prof = self.ctx.accounts.save_proxy_profile({"name": "DirectProf", "proxy_url": "direct"})
        r_ppt = self.client.post(f"/api/proxy-profiles/{prof['id']}/test", headers=self.headers, json={})
        self.assertEqual(r_ppt.status_code, 200)
        self.assertTrue(r_ppt.json()["reachable"])

        r_det = self.client.get("/api/proxy/detect", headers=self.headers)
        self.assertEqual(r_det.status_code, 200)
        self.assertIn("found", r_det.json())

        # 3) single health-check & batch health-check (scope=running)
        r_hc = self.client.post("/api/accounts/card1/health-check", headers=self.headers, json={})
        self.assertEqual(r_hc.status_code, 200)
        self.assertEqual(r_hc.json()["status"], "stopped")
        r_bhc = self.client.post("/api/accounts/health/batch", headers=self.headers, json={"scope": "running"})
        self.assertEqual(r_bhc.status_code, 200)
        self.assertEqual(r_bhc.json()["checked"], 0)

        # 4) save playbook via POST /api/accounts/{id}/playbooks & search GET /api/playbooks?q=
        r_pb = self.client.post(
            "/api/accounts/card1/playbooks",
            headers=self.headers,
            json={"name": "导出日报", "site": "github.com", "description": "daily", "content": "1. open"},
        )
        self.assertEqual(r_pb.status_code, 200)
        r_pb_q = self.client.get("/api/playbooks?q=日报", headers=self.headers)
        self.assertEqual(r_pb_q.status_code, 200)
        self.assertEqual(len(r_pb_q.json()["playbooks"]), 1)

        # 5) desktop shortcut
        with patch("hub.accounts.router.create_account_desktop_shortcut", return_value={"ok": True, "path": "C:\\Desktop\\Handoff.lnk"}):
            r_sc = self.client.post("/api/accounts/card1/shortcut", headers=self.headers, json={"app_mode": False})
        self.assertEqual(r_sc.status_code, 200)
        self.assertTrue(r_sc.json()["path"].endswith(".lnk"))

        # 6) batch tags via add_tags / remove_tags + tags field
        r_bt1 = self.client.post(
            "/api/accounts/batch",
            headers=self.headers,
            json={"account_ids": ["card1"], "action": "add_tags", "tags": ["ops", "vip"]},
        )
        self.assertEqual(r_bt1.status_code, 200)
        self.assertEqual(self.ctx.accounts.get_account("card1")["tags"], ["ops", "vip"])
        r_bt2 = self.client.post(
            "/api/accounts/batch",
            headers=self.headers,
            json={"account_ids": ["card1"], "action": "remove_tags", "tags": ["ops"]},
        )
        self.assertEqual(r_bt2.status_code, 200)
        self.assertEqual(self.ctx.accounts.get_account("card1")["tags"], ["vip"])

        # 7) batch clear cache with empty {} clears idle accounts and returns cleaned count
        r_cc = self.client.post("/api/accounts/clear-cache/batch", headers=self.headers, json={})
        self.assertEqual(r_cc.status_code, 200)
        self.assertEqual(r_cc.json()["cleaned"], 1)

        # 8) official-login/finish allows about:blank
        r_olf = self.client.post(
            "/api/official-login/finish",
            headers=self.headers,
            json={"profile_id": "blank_prof", "label": "BlankTest", "app_url": "about:blank"},
        )
        self.assertEqual(r_olf.status_code, 200)
        self.assertEqual(r_olf.json()["account"]["app_url"], "about:blank")

        # 9) delete account with wipe=1 deletes profile dir
        prof_dir = self.ctx.db.profiles_dir / "card1"
        prof_dir.mkdir(parents=True, exist_ok=True)
        (prof_dir / "marker.txt").write_text("x", encoding="utf-8")
        r_del = self.client.delete("/api/accounts/card1?wipe=1", headers=self.headers)
        self.assertEqual(r_del.status_code, 200)
        self.assertTrue(r_del.json()["profile_deleted"])
        self.assertFalse(prof_dir.exists())

    def test_cockpit_leases_audit_export_sync_update_inventory_contracts(self) -> None:
        self.ctx.accounts.create_account({"id": "cockpit1", "label": "CockpitAcc"})
        self.ctx.ai_guard.acquire_lease("cockpit1", "h1", "Agent", "browser_click")
        self.ctx.ai_guard.append_audit(account_id="cockpit1", account_label="CockpitAcc", tool_name="browser_click", status="blocked", detail="blocked test")

        # 1) /api/ai-leases returns list + DELETE /api/accounts/{id}/ai-lease works
        r_leases = self.client.get("/api/ai-leases", headers=self.headers)
        self.assertEqual(r_leases.status_code, 200)
        self.assertIsInstance(r_leases.json()["leases"], list)
        self.assertEqual(len(r_leases.json()["leases"]), 1)

        r_rel = self.client.delete("/api/accounts/cockpit1/ai-lease", headers=self.headers)
        self.assertEqual(r_rel.status_code, 200)
        self.assertTrue(r_rel.json()["released"])

        # 2) /api/audit-feed & /export auth + tool/since_hours/format params
        self.assertEqual(self.client.get("/api/audit-feed/export?format=json").status_code, 401)
        r_feed = self.client.get("/api/audit-feed?tool=click&since_hours=1&status=blocked", headers=self.headers)
        self.assertEqual(r_feed.status_code, 200)
        self.assertEqual(r_feed.json()["total"], 1)

        r_exp = self.client.get("/api/audit-feed/export?format=json&tool=click&since_hours=1", headers=self.headers)
        self.assertEqual(r_exp.status_code, 200)
        self.assertTrue(r_exp.headers["content-type"].startswith("application/json"))
        self.assertEqual(len(r_exp.json()), 1)

        # 3) export-inventory markdown format requires auth
        self.assertEqual(self.client.get("/api/accounts/export-inventory?format=markdown").status_code, 401)
        r_md = self.client.get("/api/accounts/export-inventory?format=markdown", headers=self.headers)
        self.assertEqual(r_md.status_code, 200)
        self.assertIn("CockpitAcc", r_md.text)

        # 4) cloud sync frontend field names (sync_folder / sync_auto / accounts_count / imported / updated)
        sync_dir = self.tmp_path / "cloud_sync"
        r_sc = self.client.post(
            "/api/sync/config",
            headers=self.headers,
            json={"sync_folder": str(sync_dir), "sync_auto": True, "passphrase": "sync-pass-123"},
        )
        self.assertEqual(r_sc.status_code, 200)
        self.assertTrue(r_sc.json()["sync"]["configured"])
        self.assertTrue(r_sc.json()["sync"]["auto"])

        r_sp = self.client.post("/api/sync/push", headers=self.headers, json={"sync_folder": str(sync_dir)})
        self.assertEqual(r_sp.status_code, 200)
        self.assertEqual(r_sp.json()["accounts_count"], 1)

        r_sl = self.client.post("/api/sync/pull", headers=self.headers, json={"sync_folder": str(sync_dir)})
        self.assertEqual(r_sl.status_code, 200)
        self.assertIn("imported", r_sl.json())
        self.assertIn("updated", r_sl.json())

        # 5) self-update check & apply flat params
        fake_release = {
            "tag_name": "v9.9.9",
            "html_url": "https://github.com/kyoron2/handoff-browser/releases/tag/v9.9.9",
            "body": "notes",
            "assets": [
                {
                    "name": "Handoff-9.9.9-windows-x64.zip",
                    "browser_download_url": "https://github.com/kyoron2/handoff-browser/releases/download/v9.9.9/Handoff.zip",
                    "size": 1024000,
                }
            ],
        }
        fake_resp = MagicMock()
        fake_resp.json.return_value = fake_release
        fake_resp.raise_for_status.return_value = None
        fake_client = MagicMock()
        fake_client.__enter__.return_value.get.return_value = fake_resp
        with patch("hub.system.updater.httpx.Client", return_value=fake_client):
            r_uc = self.client.get("/api/update/check", headers=self.headers)
        self.assertEqual(r_uc.status_code, 200)
        uc = r_uc.json()
        self.assertTrue(uc["has_update"])
        self.assertEqual(uc["asset_url"], fake_release["assets"][0]["browser_download_url"])
        self.assertEqual(uc["asset_size"], 1024000)

        with patch.object(self.ctx.updater, "start_apply", return_value={"state": "downloading", "progress": 5, "message": "ok"}) as m_apply:
            r_ua = self.client.post(
                "/api/update/apply",
                headers=self.headers,
                json={"asset_url": uc["asset_url"], "asset_name": uc["asset_name"], "install_kind": "portable"},
            )
        self.assertEqual(r_ua.status_code, 200)
        self.assertEqual(m_apply.call_args.args[0]["browser_download_url"], uc["asset_url"])

        # 6) /api/mcp/unified includes core tools list & /index.html injects handoff-token
        r_uni = self.client.get("/api/mcp/unified", headers=self.headers)
        self.assertEqual(r_uni.status_code, 200)
        self.assertGreaterEqual(len(r_uni.json()["tools"]), 20)

        r_idx_html = self.client.get("/index.html")
        self.assertEqual(r_idx_html.status_code, 200)
        self.assertIn(self.ctx.api_token, r_idx_html.text)

        # 7) 账号抽屉提交脱敏代理 URL 绝不覆写破坏真实代理密码
        p_acc = self.ctx.accounts.create_account(
            {"id": "proxy_keep", "label": "ProxyKeep", "proxy_url": "http://alice:TopSecretPass@127.0.0.1:7890"}
        )
        self.assertEqual(p_acc["proxy_url"], "http://***@127.0.0.1:7890")
        r_save = self.client.put(
            "/api/accounts/proxy_keep",
            headers=self.headers,
            json={"notes": "updated note", "proxy_url": p_acc["proxy_url"]},
        )
        self.assertEqual(r_save.status_code, 200)
        internal_after = self.ctx.accounts.get_account_internal("proxy_keep")
        assert internal_after is not None
        self.assertEqual(internal_after["_raw_proxy_url"], "http://alice:TopSecretPass@127.0.0.1:7890")


class HitlActionGateEndToEndTests(unittest.TestCase):
    """实时高危动作人工审批（HITL Action Gate）：点击关键词/文件上传/JS执行挂起与放行/拒绝/切只读闭环。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ctx = AppContext.build(db_path=Path(self._tmp.name) / "vault.db")
        self.app = create_app(ctx=self.ctx)
        self.client = TestClient(self.app)
        self.headers = {"X-Handoff-Token": self.ctx.api_token}
        self.service = HandoffMCPService(self.ctx)
        self.acc = self.ctx.accounts.create_account(
            {"id": "pay1", "label": "BillingAcc", "app_url": "https://dashboard.stripe.com/payments"}
        )

    def tearDown(self) -> None:
        self.service.pool.close_all()
        self.ctx.db.dispose()
        self._tmp.cleanup()

    def test_hitl_click_approve_upload_reject_and_evaluate_switch_readonly(self) -> None:
        # 创建 3 条高危审批规则：点击关键词（限定 stripe.com）、文件上传、JS 执行
        r1 = self.client.post(
            "/api/hitl/rules",
            headers=self.headers,
            json={
                "name": "支付与删除按钮确认",
                "account_id": "pay1",
                "domain_pattern": "stripe.com",
                "action_type": "click_keyword",
                "match_pattern": "支付,删除,Confirm",
                "timeout_sec": 30,
            },
        )
        self.assertEqual(r1.status_code, 200)
        r2 = self.client.post(
            "/api/hitl/rules",
            headers=self.headers,
            json={"name": "文件上传审批", "action_type": "file_upload", "timeout_sec": 30},
        )
        self.assertEqual(r2.status_code, 200)
        r3 = self.client.post(
            "/api/hitl/rules",
            headers=self.headers,
            json={"name": "脚本执行审批", "action_type": "evaluate", "timeout_sec": 30},
        )
        self.assertEqual(r3.status_code, 200)

        async def _fake_pool_call(_acc_id, _cdp, tool_name, _args):
            return {"content": [{"type": "text", "text": f"executed:{tool_name}"}], "isError": False}

        async def _run_all_scenarios() -> None:
            with (
                patch.object(self.ctx.browser, "launch", return_value={"ok": True, "cdp_http": "http://127.0.0.1:9222", "cdp_ready": True}),
                patch.object(self.service.pool, "call", side_effect=_fake_pool_call) as mock_pool,
            ):
                # 场景 1：命中点击关键词 -> 挂起 -> 人工放行 -> 工具执行成功
                t_click = asyncio.create_task(
                    self.service.execute_tool("browser_click", {"account": "pay1", "element": "确认支付订单", "ref": "e9"})
                )
                pending = []
                for _ in range(30):
                    pending = self.ctx.ai_guard.list_hitl_approvals(status="pending")
                    if pending:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(len(pending), 1)
                self.assertFalse(t_click.done())
                dec_ok = self.client.post(
                    f"/api/hitl/approvals/{pending[0]['id']}/decide",
                    headers=self.headers,
                    json={"decision": "approve", "note": "人工核对金额无误"},
                )
                self.assertEqual(dec_ok.status_code, 200)
                res_click = await asyncio.wait_for(t_click, timeout=5.0)
                self.assertFalse(res_click.is_error)
                self.assertIn("executed:browser_click", res_click.content[0].text)
                self.assertEqual(mock_pool.call_count, 1)

                # 场景 2：命中文件上传 -> 挂起 -> 人工拒绝 -> 拦截且未调 pool
                t_up = asyncio.create_task(
                    self.service.execute_tool("browser_file_upload", {"account": "pay1", "paths": ["secret.csv"]})
                )
                pending = []
                for _ in range(30):
                    pending = self.ctx.ai_guard.list_hitl_approvals(status="pending")
                    if pending:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(len(pending), 1)
                dec_rej = self.client.post(
                    f"/api/hitl/approvals/{pending[0]['id']}/decide",
                    headers=self.headers,
                    json={"decision": "reject"},
                )
                self.assertEqual(dec_rej.status_code, 200)
                res_up = await asyncio.wait_for(t_up, timeout=5.0)
                self.assertTrue(res_up.is_error)
                self.assertEqual(mock_pool.call_count, 1)

                # 场景 3：命中 browser_evaluate -> 挂起 -> 人工选择「切只读」-> 拦截且账号原子变只读
                t_eval = asyncio.create_task(
                    self.service.execute_tool("browser_evaluate", {"account": "pay1", "function": "() => document.title"})
                )
                pending = []
                for _ in range(30):
                    pending = self.ctx.ai_guard.list_hitl_approvals(status="pending")
                    if pending:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(len(pending), 1)
                dec_ro = self.client.post(
                    f"/api/hitl/approvals/{pending[0]['id']}/decide",
                    headers=self.headers,
                    json={"decision": "readonly"},
                )
                self.assertEqual(dec_ro.status_code, 200)
                self.assertTrue(dec_ro.json()["approval"]["switched_readonly"])
                res_eval = await asyncio.wait_for(t_eval, timeout=5.0)
                self.assertTrue(res_eval.is_error)
                self.assertTrue(self.ctx.accounts.get_account("pay1")["ai_readonly"])

                # 后续写操作立即被只读护栏拦截
                res_after = await self.service.execute_tool("browser_click", {"account": "pay1", "element": "普通按钮"})
                self.assertTrue(res_after.is_error)
                self.assertIn("只读", res_after.content[0].text)

        asyncio.run(_run_all_scenarios())

        # 校验完整审计日志落盘
        events = self.ctx.ai_guard.list_audit_events(limit=50)
        statuses = {e["status"] for e in events}
        for required_status in ("hitl_pending", "hitl_approved", "hitl_rejected", "hitl_readonly"):
            self.assertIn(required_status, statuses)


if __name__ == "__main__":
    unittest.main()
