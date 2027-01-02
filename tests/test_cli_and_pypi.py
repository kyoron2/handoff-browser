"""Handoff 独立跨平台 CLI、治理/备份命令、本地 Web 控制台与 PyPI 打包规范全量测试套件。"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx

from hub import __version__
from hub.cli import main as cli_main
from hub.cli.output import display_width, pad_display, render_table, strip_ansi, truncate_display
from hub.cli.parser import build_parser
from hub.core.context import AppContext
from hub.core.crypto import generate_totp
from hub.mcp.installer import (
    CLIENT_ALIASES,
    SUPPORTED_CLIENTS,
    _mcp_client_config_path,
    detect_installed_clients,
    resolve_client_key,
)
from hub.mcp.server import HandoffMCPService

REPO_ROOT = Path(__file__).resolve().parent.parent
TEST_WEB_PORT = 18429


def _run_cli(
    argv: list[str],
    *,
    stdin_text: str = "",
    env_overrides: dict[str, str | None] | None = None,
) -> tuple[int, str, str]:
    """在当前进程内捕获 stdout/stderr 执行 hub.cli.main，返回 (exit_code, stdout, stderr)。"""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    in_buf = io.StringIO(stdin_text)

    saved_env: dict[str, str | None] = {}
    if env_overrides:
        for k, v in env_overrides.items():
            saved_env[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    try:
        with redirect_stdout(out_buf), redirect_stderr(err_buf), patch.object(sys, "stdin", in_buf):
            rc = cli_main(argv)
    finally:
        for k, prev in saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
    return rc, out_buf.getvalue(), err_buf.getvalue()


class CLIGlobalAndOutputTests(unittest.TestCase):
    """全局参数位置无关、退出码、JSON 错误信封、帮助文案与 CJK 表格排版测试。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.data_dir = self.tmp_path / "data"
        self.cfg_path = self.tmp_path / "isolated_config" / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_all_subcommand_help_renders_without_format_error(self) -> None:
        """递归遍历所有子命令与分组的 format_help()，杜绝未转义 % 等 argparse 崩溃。"""
        parser = build_parser()
        visited = 0

        def _walk(p: Any) -> None:
            nonlocal visited
            text = p.format_help()
            self.assertTrue(text.strip())
            visited += 1
            for action in p._actions:
                choices = getattr(action, "choices", None)
                if isinstance(choices, dict):
                    for sub in choices.values():
                        _walk(sub)

        _walk(parser)
        self.assertGreaterEqual(visited, 25)

    def test_version_plain_and_json(self) -> None:
        rc, out, err = _run_cli(["--version"])
        self.assertEqual(rc, 0, err)
        self.assertIn(__version__, out)

        rc_j, out_j, err_j = _run_cli(["--json", "-V"])
        self.assertEqual(rc_j, 0, err_j)
        parsed = json.loads(out_j)
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["version"], __version__)

        # 放在子命令之后同样生效。
        rc_after, out_after, _ = _run_cli(["ls", "--version", "--json"])
        self.assertEqual(rc_after, 0)
        self.assertEqual(json.loads(out_after)["version"], __version__)

    def test_global_flags_before_and_after_subcommands_never_mutate_config(self) -> None:
        with patch("hub.core.config.user_config_path", return_value=self.cfg_path):
            # 1) --data-dir 与 --json 放在子命令前
            rc1, out1, err1 = _run_cli(["--data-dir", str(self.data_dir), "--json", "add", "BeforeFlag"])
            self.assertEqual(rc1, 0, err1)
            self.assertTrue(json.loads(out1)["ok"])

            # 2) --data-dir 与 --json 放在子命令后
            rc2, out2, err2 = _run_cli(["add", "AfterFlag", "--json", "--data-dir", str(self.data_dir)])
            self.assertEqual(rc2, 0, err2)
            self.assertTrue(json.loads(out2)["ok"])

            # 3) --json 放在子命令组与叶子命令之间
            rc3, out3, err3 = _run_cli(["guard", "--json", "status", "--data-dir", str(self.data_dir)])
            self.assertEqual(rc3, 0, err3)
            data3 = json.loads(out3)
            self.assertTrue(data3["ok"])
            self.assertEqual(len(data3["accounts"]), 2)

            # 4) --data-dir 绝不修改全局 config.json
            self.assertFalse(self.cfg_path.exists())
            self.assertTrue((self.data_dir / "vault.db").is_file())

    def test_exit_codes_and_json_error_envelopes_redact_proxy_creds(self) -> None:
        # 退出码 2：参数用法错误（含 --json 输出结构化错误信封）
        rc_usage, out_u, _ = _run_cli(["--json", "ls", "--nonexistent-flag"])
        self.assertEqual(rc_usage, 2)
        err_u = json.loads(out_u)
        self.assertFalse(err_u["ok"])
        self.assertEqual(err_u["code"], "usage_error")

        # 退出码 2：子命令组缺少具体操作
        rc_grp, out_g, _ = _run_cli(["guard", "--json"])
        self.assertEqual(rc_grp, 2)
        self.assertEqual(json.loads(out_g)["code"], "usage_error")

        # 退出码 2：参数校验错误，且错误信封绝不泄露代理口令
        rc_val, out_v, _ = _run_cli(
            [
                "--data-dir",
                str(self.data_dir),
                "--json",
                "add",
                "BadProxy",
                "--proxy",
                "http://alice:TopSecretProxyPass@127.0.0.1:7890/badpath",
            ]
        )
        self.assertEqual(rc_val, 2)
        self.assertNotIn("TopSecretProxyPass", out_v)
        self.assertFalse(json.loads(out_v)["ok"])

        # 退出码 3：NotFoundError
        rc_nf, out_nf, _ = _run_cli(["--data-dir", str(self.data_dir), "show", "missing-id", "--json"])
        self.assertEqual(rc_nf, 3)
        self.assertEqual(json.loads(out_nf)["code"], "not_found")

        # 退出码 1：RuntimeError 且剥离代理凭据
        with patch("hub.cli.commands_accounts.cmd_ls", side_effect=RuntimeError("boom http://u:LeakMe99@127.0.0.1:7890")):
            rc_rt, out_rt, _ = _run_cli(["--data-dir", str(self.data_dir), "ls", "--json"])
        self.assertEqual(rc_rt, 1)
        self.assertNotIn("LeakMe99", out_rt)
        err_rt = json.loads(out_rt)
        self.assertEqual(err_rt["code"], "runtime_error")
        self.assertIn("***@127.0.0.1:7890", err_rt["error"])

    def test_cjk_display_width_and_table_alignment(self) -> None:
        self.assertEqual(display_width("Work"), 4)
        self.assertEqual(display_width("中文账号"), 8)
        self.assertEqual(display_width("\x1b[32m运行中\x1b[0m"), 6)
        self.assertEqual(display_width(pad_display("中文", 8)), 8)
        self.assertLessEqual(display_width(truncate_display("非常长的中文账号名称测试", 10)), 10)
        table = render_table(
            ["ID", "名称", "状态"],
            [["acc1", "工作邮箱", "running"], ["acc2", "Work", "stopped"]],
        )
        lines = [strip_ansi(line) for line in table.splitlines()]
        self.assertEqual(len(lines), 4)
        # 表格各行显示宽度对齐
        self.assertEqual(display_width(lines[0]), display_width(lines[1]))
        self.assertEqual(display_width(lines[2]), display_width(lines[3]))


class CLIAccountsAndWindowCommandsTests(unittest.TestCase):
    """账号 CRUD、TOTP 零密钥泄露、过滤查询与浏览器窗口命令（Mock）测试。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.base_args = ["--data-dir", str(self.data_dir)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_account_crud_filters_and_secret_redaction(self) -> None:
        # add（带密码 stdin、TOTP 密钥、带认证代理）
        rc, out, err = _run_cli(
            self.base_args
            + [
                "add",
                "工作 GitHub",
                "--id",
                "work_gh",
                "--email",
                "work@example.com",
                "--url",
                "https://github.com",
                "--browser",
                "chrome",
                "--tier",
                "hot",
                "--proxy",
                "http://bob:ProxyPass123@127.0.0.1:7890",
                "--tag",
                "dev",
                "--tag",
                "corp",
                "--notes",
                "主开发号",
                "--pin",
                "--totp-secret",
                "JBSWY3DPEHPK3PXP",
                "--password-stdin",
                "--json",
            ],
            stdin_text="SuperSecretPassword!\n",
        )
        self.assertEqual(rc, 0, err)
        for secret in ("SuperSecretPassword!", "JBSWY3DPEHPK3PXP", "ProxyPass123"):
            self.assertNotIn(secret, out)
            self.assertNotIn(secret, err)
        acc = json.loads(out)["account"]
        self.assertEqual(acc["id"], "work_gh")
        self.assertTrue(acc["has_password"])
        self.assertTrue(acc["has_totp"])
        self.assertTrue(acc["proxy_has_auth"])
        self.assertIn("***@127.0.0.1:7890", acc["proxy_url"])
        self.assertTrue(acc["pinned"])

        # 再建第二个账号测试 ls 过滤
        rc2, _, err2 = _run_cli(
            self.base_args + ["add", "Personal Mail", "--id", "pers1", "--email", "me@example.com", "--tag", "personal"]
        )
        self.assertEqual(rc2, 0, err2)

        # ls --tag / --search / --running（Mock running_ids）
        rc_tag, out_tag, _ = _run_cli(self.base_args + ["ls", "--tag", "dev", "--json"])
        self.assertEqual(rc_tag, 0)
        self.assertEqual([a["id"] for a in json.loads(out_tag)["accounts"]], ["work_gh"])

        rc_search, out_search, _ = _run_cli(self.base_args + ["ls", "--search", "me@example", "--json"])
        self.assertEqual(rc_search, 0)
        self.assertEqual([a["id"] for a in json.loads(out_search)["accounts"]], ["pers1"])

        with (
            patch("hub.browser.service.BrowserService.running_ids", return_value=["work_gh"]),
            patch("hub.browser.service.BrowserService.running_cdp_ports", return_value={"work_gh": 9222}),
        ):
            rc_run, out_run, _ = _run_cli(self.base_args + ["ls", "--running", "--json"])
            self.assertEqual(rc_run, 0)
            run_items = json.loads(out_run)["accounts"]
            self.assertEqual(len(run_items), 1)
            self.assertEqual(run_items[0]["cdp_port"], 9222)

            # 非 JSON 表格输出同样脱敏
            rc_tbl, out_tbl, _ = _run_cli(self.base_args + ["ls"])
            self.assertEqual(rc_tbl, 0)
            self.assertIn("work_gh", out_tbl)
            self.assertIn("CDP:9222", out_tbl)
            self.assertNotIn("SuperSecretPassword!", out_tbl)
            self.assertNotIn("JBSWY3DPEHPK3PXP", out_tbl)

        # show（JSON + 文本，不泄露密码/TOTP/代理密码）
        rc_show, out_show, _ = _run_cli(self.base_args + ["show", "work@example.com", "--json"])
        self.assertEqual(rc_show, 0)
        for secret in ("SuperSecretPassword!", "JBSWY3DPEHPK3PXP", "ProxyPass123"):
            self.assertNotIn(secret, out_show)
        self.assertEqual(json.loads(out_show)["account"]["id"], "work_gh")

        rc_show_txt, out_show_txt, _ = _run_cli(self.base_args + ["show", "work_gh"])
        self.assertEqual(rc_show_txt, 0)
        for secret in ("SuperSecretPassword!", "JBSWY3DPEHPK3PXP", "ProxyPass123"):
            self.assertNotIn(secret, out_show_txt)

        # totp（核验 6 位动态码且严禁泄露密钥；含 --copy mock）
        with patch("hub.cli.commands_accounts.copy_secret_to_clipboard") as mock_clip:
            rc_totp, out_totp, err_totp = _run_cli(self.base_args + ["totp", "work_gh", "--copy", "--json"])
        self.assertEqual(rc_totp, 0, err_totp)
        self.assertNotIn("JBSWY3DPEHPK3PXP", out_totp)
        totp_data = json.loads(out_totp)
        self.assertEqual(totp_data["code"], generate_totp("JBSWY3DPEHPK3PXP")["code"])
        self.assertTrue(totp_data["copied"])
        mock_clip.assert_called_once()

        # 未配置 TOTP 的账号返回退出码 3
        rc_nototp, _, _ = _run_cli(self.base_args + ["totp", "pers1", "--json"])
        self.assertEqual(rc_nototp, 3)

        # edit（改名、加删标签、取消置顶、清空密码与 TOTP）
        rc_ed, out_ed, err_ed = _run_cli(
            self.base_args
            + [
                "edit",
                "work_gh",
                "--label",
                "Work GitHub Updated",
                "--add-tag",
                "ops",
                "--remove-tag",
                "corp",
                "--unpin",
                "--clear-password",
                "--clear-totp",
                "--json",
            ]
        )
        self.assertEqual(rc_ed, 0, err_ed)
        ed_acc = json.loads(out_ed)["account"]
        self.assertEqual(ed_acc["label"], "Work GitHub Updated")
        self.assertEqual(ed_acc["tags"], ["dev", "ops"])
        self.assertFalse(ed_acc["pinned"])
        self.assertFalse(ed_acc["has_password"])
        self.assertFalse(ed_acc["has_totp"])

        # edit 不带任何字段返回退出码 2
        rc_ed_empty, _, _ = _run_cli(self.base_args + ["edit", "work_gh", "--json"])
        self.assertEqual(rc_ed_empty, 2)

        # rm --yes --delete-profile
        fake_profile = self.data_dir / "profiles" / "pers1"
        fake_profile.mkdir(parents=True, exist_ok=True)
        (fake_profile / "dummy.txt").write_text("x", encoding="utf-8")
        with patch("hub.browser.service.BrowserService.stop", return_value={"ok": True, "stopped": False}):
            rc_rm, out_rm, err_rm = _run_cli(self.base_args + ["rm", "pers1", "--yes", "--delete-profile", "--json"])
        self.assertEqual(rc_rm, 0, err_rm)
        self.assertTrue(json.loads(out_rm)["profile_deleted"])
        self.assertFalse(fake_profile.exists())

    def test_mocked_window_lifecycle_commands(self) -> None:
        rc, _, err = _run_cli(self.base_args + ["add", "BrowserTest", "--id", "bt1", "--url", "https://github.com"])
        self.assertEqual(rc, 0, err)

        # open
        fake_launch = {
            "ok": True,
            "reused": False,
            "account_id": "bt1",
            "cdp_port": 9225,
            "cdp_http": "http://127.0.0.1:9225",
            "cdp_ws": "ws://127.0.0.1:9225/devtools/browser/abc",
            "proxy": "direct",
        }
        with patch("hub.browser.service.BrowserService.launch", return_value=fake_launch) as m_launch:
            rc_o, out_o, _ = _run_cli(self.base_args + ["open", "bt1", "--app", "--no-delegate", "--json"])
        self.assertEqual(rc_o, 0)
        self.assertEqual(json.loads(out_o)["cdp_port"], 9225)
        m_launch.assert_called_once()
        _, kwargs = m_launch.call_args
        self.assertEqual(kwargs["mode"], "app")
        self.assertTrue(kwargs["enable_cdp"])
        self.assertFalse(kwargs["allow_delegate"])

        # open --clean 关闭 CDP
        with patch("hub.browser.service.BrowserService.launch", return_value={**fake_launch, "cdp_port": None, "cdp_http": ""}) as m_clean:
            rc_oc, _, _ = _run_cli(self.base_args + ["open", "bt1", "--clean"])
        self.assertEqual(rc_oc, 0)
        self.assertFalse(m_clean.call_args.kwargs["enable_cdp"])

        # tabs list & --open
        fake_tabs = [{"id": "t1", "title": "GitHub", "url": "https://github.com/"}]
        with patch("hub.browser.service.BrowserService.list_tabs", return_value=fake_tabs):
            rc_t, out_t, _ = _run_cli(self.base_args + ["tabs", "bt1", "--json"])
        self.assertEqual(rc_t, 0)
        self.assertEqual(json.loads(out_t)["count"], 1)

        with patch("hub.browser.service.BrowserService.open_url", return_value={"ok": True, "url": "https://example.com"}) as m_open_url:
            rc_to, out_to, _ = _run_cli(self.base_args + ["tabs", "bt1", "--open", "https://example.com", "--json"])
        self.assertEqual(rc_to, 0)
        self.assertEqual(json.loads(out_to)["url"], "https://example.com")
        m_open_url.assert_called_once_with("bt1", "https://example.com")

        # cdp（未运行报 3；--launch 自动启动）
        with patch("hub.browser.service.BrowserService.get_cdp_info", return_value=None):
            rc_cdp_miss, _, _ = _run_cli(self.base_args + ["cdp", "bt1", "--json"])
        self.assertEqual(rc_cdp_miss, 3)

        with (
            patch("hub.browser.service.BrowserService.get_cdp_info", return_value=None),
            patch("hub.browser.service.BrowserService.launch", return_value=fake_launch),
        ):
            rc_cdp_l, out_cdp_l, _ = _run_cli(self.base_args + ["cdp", "bt1", "--launch", "--json"])
        self.assertEqual(rc_cdp_l, 0)
        self.assertEqual(json.loads(out_cdp_l)["cdp_http"], "http://127.0.0.1:9225")

        # health
        fake_health = [
            {"account_id": "bt1", "status": "healthy", "tabs_checked": 2, "reason": "ok", "matched_url": ""}
        ]
        with patch("hub.browser.service.BrowserService.batch_check_health", return_value=fake_health):
            rc_h, out_h, _ = _run_cli(self.base_args + ["health", "bt1", "--json"])
        self.assertEqual(rc_h, 0)
        self.assertEqual(json.loads(out_h)["results"][0]["status"], "healthy")

        # clear-cache
        with patch(
            "hub.browser.service.BrowserService.batch_clear_cache",
            return_value={"ok": True, "freed_mb": 12.5, "results": [{"ok": True, "account_id": "bt1", "freed_mb": 12.5, "size_mb": 40.0}]},
        ):
            rc_cc, out_cc, _ = _run_cli(self.base_args + ["clear-cache", "bt1", "--json"])
        self.assertEqual(rc_cc, 0)
        self.assertEqual(json.loads(out_cc)["freed_mb"], 12.5)

        rc_cc_err, _, _ = _run_cli(self.base_args + ["clear-cache", "--json"])
        self.assertEqual(rc_cc_err, 2)

        # stop（指定账号 + --all + 无参数报错 2）
        with patch("hub.browser.service.BrowserService.stop_multiple", return_value={"ok": True, "stopped": 1, "results": []}):
            rc_s, out_s, _ = _run_cli(self.base_args + ["stop", "bt1", "--json"])
        self.assertEqual(rc_s, 0)
        self.assertEqual(json.loads(out_s)["stopped"], 1)

        rc_s_err, _, _ = _run_cli(self.base_args + ["stop", "--json"])
        self.assertEqual(rc_s_err, 2)

        # login --no-wait & complete-login & interactive login
        with patch(
            "hub.browser.service.BrowserService.start_official_login",
            return_value={"profile_id": "new1", "browser": "edge", "proxy": "direct", "pid": 1234},
        ):
            rc_lnw, out_lnw, err_lnw = _run_cli(
                self.base_args + ["login", "--label", "LoginFlow", "--url", "https://github.com/login", "--no-wait", "--json"]
            )
        self.assertEqual(rc_lnw, 0, err_lnw)
        lnw = json.loads(out_lnw)
        self.assertTrue(lnw["ok"])
        self.assertFalse(lnw["waiting"])
        self.assertIn("complete-login", lnw["next_command"])
        new_acc_id = lnw["account_id"]

        with (
            patch("hub.browser.service.BrowserService.stop", return_value={"ok": True, "stopped": True}),
            patch("hub.browser.service.BrowserService.poll_official_login", return_value={"email": "detected@github.com"}),
            patch("hub.browser.service.BrowserService.launch", return_value=fake_launch),
        ):
            rc_cl, out_cl, err_cl = _run_cli(self.base_args + ["complete-login", new_acc_id, "--json"])
        self.assertEqual(rc_cl, 0, err_cl)
        cl_data = json.loads(out_cl)
        self.assertEqual(cl_data["detected_email"], "detected@github.com")
        self.assertEqual(cl_data["account"]["email"], "detected@github.com")

        # 交互式 login（回车继续，--no-cdp）
        with (
            patch("hub.browser.service.BrowserService.stop", return_value={"ok": True, "stopped": False}),
            patch(
                "hub.browser.service.BrowserService.start_official_login",
                return_value={"profile_id": "bt1", "browser": "edge", "proxy": "direct", "pid": 4321},
            ),
            patch("hub.browser.service.BrowserService.poll_official_login", return_value={"email": "bt@example.com"}),
        ):
            rc_li, out_li, err_li = _run_cli(
                self.base_args + ["login", "bt1", "--no-cdp", "--json"],
                stdin_text="\n",
            )
        self.assertEqual(rc_li, 0, err_li)
        self.assertEqual(json.loads(out_li)["account"]["email"], "bt@example.com")


class CLIResourcesCommandsTests(unittest.TestCase):
    """代理预设（脱敏+探测）、情景工作区与 Playbooks CLI 命令测试。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.data_dir = self.tmp_path / "data"
        self.base_args = ["--data-dir", str(self.data_dir)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_proxy_crud_redaction_and_mocked_probe(self) -> None:
        # save（含认证凭据，输出必须脱敏）
        rc_s, out_s, err_s = _run_cli(
            self.base_args + ["proxy", "save", "JP Node", "http://alice:MegaSecret99@127.0.0.1:7890", "--note", "tokyo", "--json"]
        )
        self.assertEqual(rc_s, 0, err_s)
        self.assertNotIn("MegaSecret99", out_s)
        prof = json.loads(out_s)["profile"]
        self.assertTrue(prof["has_auth"])
        self.assertEqual(prof["proxy_url"], "http://***@127.0.0.1:7890")

        # ls（脱敏）
        rc_l, out_l, _ = _run_cli(self.base_args + ["proxy", "ls", "--json"])
        self.assertEqual(rc_l, 0)
        self.assertNotIn("MegaSecret99", out_l)
        self.assertEqual(json.loads(out_l)["count"], 1)

        # probe --tcp-only（按预设名称，mock probe_proxy_tcp）
        with patch(
            "hub.cli.commands_resources.probe_proxy_tcp",
            return_value={"mode": "proxy", "reachable": True, "latency_ms": 12.3, "proxy_display": "http://***@127.0.0.1:7890", "error": ""},
        ) as m_tcp:
            rc_p1, out_p1, _ = _run_cli(self.base_args + ["proxy", "probe", "JP Node", "--tcp-only", "--json"])
        self.assertEqual(rc_p1, 0)
        self.assertNotIn("MegaSecret99", out_p1)
        p1 = json.loads(out_p1)
        self.assertTrue(p1["ok"])
        self.assertIn("JP Node", p1["profile"])
        m_tcp.assert_called_once()

        # probe 全链路探测失败时返回 exit code 1 且不泄密
        with patch(
            "hub.cli.commands_resources.test_proxy_connectivity",
            return_value={"ok": False, "mode": "custom", "proxy": "http://***@127.0.0.1:7890", "latency_ms": 50, "error": "unreachable"},
        ):
            rc_p2, out_p2, _ = _run_cli(self.base_args + ["proxy", "probe", "JP Node", "--json"])
        self.assertEqual(rc_p2, 1)
        self.assertNotIn("MegaSecret99", out_p2)
        self.assertFalse(json.loads(out_p2)["ok"])

        # rm
        rc_rm, out_rm, _ = _run_cli(self.base_args + ["proxy", "rm", "JP Node", "--json"])
        self.assertEqual(rc_rm, 0)
        self.assertTrue(json.loads(out_rm)["deleted"])

    def test_workspace_set_crud_and_mocked_open_stop(self) -> None:
        _run_cli(self.base_args + ["add", "Alpha", "--id", "acc_alpha"])
        _run_cli(self.base_args + ["add", "Beta", "--id", "acc_beta"])

        rc_s, out_s, err_s = _run_cli(
            self.base_args + ["set", "save", "Daily", "-a", "Alpha", "-a", "acc_beta", "--color", "#22c55e", "--json"]
        )
        self.assertEqual(rc_s, 0, err_s)
        ws = json.loads(out_s)["workspace_set"]
        self.assertEqual(ws["account_ids"], ["acc_alpha", "acc_beta"])

        rc_l, out_l, _ = _run_cli(self.base_args + ["set", "ls", "--json"])
        self.assertEqual(rc_l, 0)
        self.assertEqual(json.loads(out_l)["count"], 1)

        with patch(
            "hub.browser.service.BrowserService.launch_multiple",
            return_value={"ok": True, "launched": 2, "results": [{"account_id": "acc_alpha", "ok": True}, {"account_id": "acc_beta", "ok": True}]},
        ) as m_lm:
            rc_o, out_o, _ = _run_cli(self.base_args + ["set", "open", "Daily", "--no-cdp", "--json"])
        self.assertEqual(rc_o, 0)
        self.assertEqual(json.loads(out_o)["launched"], 2)
        m_lm.assert_called_once_with(["acc_alpha", "acc_beta"], enable_cdp=False)

        with patch(
            "hub.browser.service.BrowserService.stop_multiple",
            return_value={"ok": True, "stopped": 2, "results": []},
        ) as m_sm:
            rc_st, out_st, _ = _run_cli(self.base_args + ["set", "stop", "Daily", "--json"])
        self.assertEqual(rc_st, 0)
        self.assertEqual(json.loads(out_st)["stopped"], 2)
        m_sm.assert_called_once_with(["acc_alpha", "acc_beta"])

        rc_rm, out_rm, _ = _run_cli(self.base_args + ["set", "rm", "Daily", "--json"])
        self.assertEqual(rc_rm, 0)
        self.assertTrue(json.loads(out_rm)["deleted"])

    def test_playbook_crud_verify_and_templates(self) -> None:
        _run_cli(self.base_args + ["add", "GH Account", "--id", "gh1", "--url", "https://github.com/org"])

        # --templates
        rc_tpl, out_tpl, err_tpl = _run_cli(self.base_args + ["playbook", "ls", "--templates", "--json"])
        self.assertEqual(rc_tpl, 0, err_tpl)
        self.assertGreaterEqual(json.loads(out_tpl)["count"], 3)

        # save draft via --file
        md_file = self.tmp_path / "flow.md"
        md_file.write_text("1. Open PR page\n2. Review changes\n", encoding="utf-8")
        rc_sv, out_sv, err_sv = _run_cli(
            self.base_args
            + [
                "playbook",
                "save",
                "PR Review",
                "--site",
                "github.com",
                "--account",
                "gh1",
                "--description",
                "Review PRs",
                "--file",
                str(md_file),
                "--status",
                "draft",
                "--json",
            ]
        )
        self.assertEqual(rc_sv, 0, err_sv)
        pb = json.loads(out_sv)["playbook"]
        self.assertEqual(pb["status"], "draft")
        pb_id = pb["id"]
        self.assertTrue(pb_id.startswith("github.com/"))

        # ls --account
        rc_ls, out_ls, _ = _run_cli(self.base_args + ["playbook", "ls", "--account", "gh1", "--json"])
        self.assertEqual(rc_ls, 0)
        self.assertEqual(json.loads(out_ls)["count"], 1)

        # show
        rc_sh, out_sh, _ = _run_cli(self.base_args + ["playbook", "show", pb_id, "--json"])
        self.assertEqual(rc_sh, 0)
        self.assertIn("Open PR page", json.loads(out_sh)["playbook"]["content"])

        # verify
        rc_ver, out_ver, _ = _run_cli(self.base_args + ["playbook", "verify", pb_id, "--json"])
        self.assertEqual(rc_ver, 0)
        self.assertEqual(json.loads(out_ver)["playbook"]["status"], "verified")

        # rm
        rc_rm, out_rm, _ = _run_cli(self.base_args + ["playbook", "rm", pb_id, "--json"])
        self.assertEqual(rc_rm, 0)
        self.assertTrue(json.loads(out_rm)["deleted"])


class CLIGovernanceCommandsTests(unittest.TestCase):
    """AI 护栏（CLI 可改、MCP 拦截、全局急停不覆盖单账号）与审计日志防公式注入导出测试。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.data_dir = self.tmp_path / "data"
        self.base_args = ["--data-dir", str(self.data_dir)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_guard_pause_resume_preserves_per_account_and_mcp_still_blocks_guard_edits(self) -> None:
        _run_cli(self.base_args + ["add", "AccA", "--id", "acc_a"])
        _run_cli(self.base_args + ["add", "AccB", "--id", "acc_b"])

        # CLI 设置 acc_a 单账号暂停 + 只读 + 白名单域名
        rc_set, out_set, err_set = _run_cli(
            self.base_args
            + ["guard", "set", "acc_a", "--paused", "on", "--readonly", "on", "--domains", "github.com,*.openai.com", "--json"]
        )
        self.assertEqual(rc_set, 0, err_set)
        g = json.loads(out_set)["guard"]
        self.assertTrue(g["ai_paused"])
        self.assertTrue(g["ai_readonly"])
        self.assertEqual(g["ai_allowed_domains"], "github.com,openai.com")

        # 全局急停 -> 恢复，验证绝不覆写 acc_a 自身的 ai_paused=True
        rc_p, out_p, _ = _run_cli(self.base_args + ["guard", "pause", "--json"])
        self.assertEqual(rc_p, 0)
        self.assertTrue(json.loads(out_p)["global_ai_paused"])

        rc_r, out_r, _ = _run_cli(self.base_args + ["guard", "resume", "--json"])
        self.assertEqual(rc_r, 0)
        self.assertFalse(json.loads(out_r)["global_ai_paused"])

        rc_st, out_st, _ = _run_cli(self.base_args + ["guard", "status", "--json"])
        self.assertEqual(rc_st, 0)
        status_map = {a["id"]: a for a in json.loads(out_st)["accounts"]}
        self.assertTrue(status_map["acc_a"]["ai_paused"])
        self.assertFalse(status_map["acc_b"]["ai_paused"])

        # 验证 MCP 依然严禁修改护栏字段，而 CLI guard set 可以正常修改！
        ctx = AppContext.build(db_path=self.data_dir / "vault.db")
        try:
            mcp_svc = HandoffMCPService(ctx)
            try:
                res_ro = asyncio.run(mcp_svc.execute_tool("update_account", {"account": "acc_b", "ai_readonly": True}))
                res_ps = asyncio.run(mcp_svc.execute_tool("update_account", {"account": "acc_b", "ai_paused": True}))
                res_dm = asyncio.run(
                    mcp_svc.execute_tool("update_account", {"account": "acc_b", "ai_allowed_domains": "evil.com"})
                )
                self.assertTrue(res_ro.is_error)
                self.assertTrue(res_ps.is_error)
                self.assertTrue(res_dm.is_error)
            finally:
                mcp_svc.pool.close_all()

            # 写入一条活跃租约，测试 guard status 展示与 guard release-lease 强制释放
            ctx.ai_guard.acquire_lease("acc_b", "holder-test", "TestAgent", "browser_click", ttl_seconds=120)
        finally:
            ctx.db.dispose()

        rc_st2, out_st2, _ = _run_cli(self.base_args + ["guard", "status", "--json"])
        self.assertEqual(rc_st2, 0)
        self.assertEqual(len(json.loads(out_st2)["active_leases"]), 1)

        rc_rel, out_rel, _ = _run_cli(self.base_args + ["guard", "release-lease", "acc_b", "--json"])
        self.assertEqual(rc_rel, 0)
        self.assertTrue(json.loads(out_rel)["released"])

        rc_rel2, out_rel2, _ = _run_cli(self.base_args + ["guard", "release-lease", "acc_b", "--json"])
        self.assertEqual(rc_rel2, 0)
        self.assertFalse(json.loads(out_rel2)["released"])

    def test_audit_ls_export_csv_formula_neutralization_and_clear(self) -> None:
        ctx = AppContext.build(db_path=self.data_dir / "vault.db")
        try:
            ctx.accounts.create_account({"id": "aud1", "label": "=HYPERLINK(\"http://evil\")"})
            ctx.ai_guard.append_audit(
                account_id="aud1",
                account_label="=HYPERLINK(\"http://evil\")",
                tool_name="browser_navigate",
                status="blocked",
                detail="=CMD|' /C calc'!A0",
            )
            ctx.ai_guard.append_audit(
                account_id="aud1",
                account_label="Safe",
                tool_name="browser_click",
                status="ok",
                detail="+1+1",
            )
        finally:
            ctx.db.dispose()

        rc_ls, out_ls, err_ls = _run_cli(self.base_args + ["audit", "ls", "--status", "blocked", "--json"])
        self.assertEqual(rc_ls, 0, err_ls)
        ls_data = json.loads(out_ls)
        self.assertEqual(ls_data["count"], 1)
        self.assertEqual(ls_data["events"][0]["tool_name"], "browser_navigate")

        csv_out = self.tmp_path / "audit.csv"
        rc_exp, out_exp, err_exp = _run_cli(self.base_args + ["audit", "export", str(csv_out), "--json"])
        self.assertEqual(rc_exp, 0, err_exp)
        self.assertEqual(json.loads(out_exp)["count"], 2)
        raw_bytes = csv_out.read_bytes()
        self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.DictReader(io.StringIO(raw_bytes.decode("utf-8-sig"))))
        details = {r["tool_name"]: r["detail"] for r in rows}
        self.assertEqual(details["browser_navigate"], "'=CMD|' /C calc'!A0")
        self.assertEqual(details["browser_click"], "'+1+1")
        labels = {r["tool_name"]: r["account_label"] for r in rows}
        self.assertTrue(labels["browser_navigate"].startswith("'="))

        rc_clr, out_clr, err_clr = _run_cli(self.base_args + ["audit", "clear", "-y", "--json"])
        self.assertEqual(rc_clr, 0, err_clr)
        self.assertEqual(json.loads(out_clr)["deleted"], 2)


class CLISystemAndWebCommandsTests(unittest.TestCase):
    """doctor、data-dir、.ghub/清单备份、install-mcp 与本地 Web 控制台实测。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.data_dir = self.tmp_path / "data"
        self.base_args = ["--data-dir", str(self.data_dir)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_doctor_command(self) -> None:
        # 使用临时端口，不触碰默认端口 18420
        rc, out, err = _run_cli(self.base_args + ["doctor", "--port", str(TEST_WEB_PORT), "--json"])
        self.assertEqual(rc, 0, err)
        rep = json.loads(out)
        self.assertEqual(rep["version"], __version__)
        self.assertEqual(Path(rep["data_dir"]["path"]).resolve(), self.data_dir.resolve())
        self.assertEqual(rep["service"]["port"], TEST_WEB_PORT)

        rc_txt, out_txt, _ = _run_cli(self.base_args + ["doctor", "--port", str(TEST_WEB_PORT)])
        self.assertEqual(rc_txt, 0)
        self.assertIn("Handoff Doctor", out_txt)

    def test_data_dir_show_set_reset_and_import_legacy_isolated(self) -> None:
        import hub.core.config as cfg_mod

        fake_cfg = self.tmp_path / "user_cfg" / "config.json"
        orig_globals = (cfg_mod.DATA_DIR, cfg_mod.PROFILES_DIR, cfg_mod.DB_PATH)
        src_dir = self.tmp_path / "dir_a"
        dst_dir = self.tmp_path / "dir_b"
        legacy_dir = self.tmp_path / "legacy_dir"

        try:
            with patch("hub.core.config.user_config_path", return_value=fake_cfg):
                # 创建测试账号到 src_dir
                rc_add, _, _ = _run_cli(["--data-dir", str(src_dir), "add", "MigAcc", "--id", "mig1"])
                self.assertEqual(rc_add, 0)

                rc_show, out_show, err_show = _run_cli(["--data-dir", str(src_dir), "data-dir", "show", "--json"])
                self.assertEqual(rc_show, 0, err_show)
                self.assertEqual(Path(json.loads(out_show)["current"]).resolve(), src_dir.resolve())

                # set --migrate（仅写隔离的 fake_cfg）
                rc_set, out_set, err_set = _run_cli(
                    ["--data-dir", str(src_dir), "data-dir", "set", str(dst_dir), "--migrate", "--json"]
                )
                self.assertEqual(rc_set, 0, err_set)
                set_res = json.loads(out_set)
                self.assertTrue(set_res["ok"])
                self.assertTrue(set_res["copied_db"])
                self.assertTrue(fake_cfg.is_file())
                self.assertEqual(Path(json.loads(fake_cfg.read_text(encoding="utf-8"))["data_dir"]).resolve(), dst_dir.resolve())

                # 验证迁移后的 dst_dir 包含账号 mig1
                rc_ls, out_ls, _ = _run_cli(["--data-dir", str(dst_dir), "ls", "--json"])
                self.assertEqual(rc_ls, 0)
                self.assertEqual([a["id"] for a in json.loads(out_ls)["accounts"]], ["mig1"])

                # reset（恢复默认并从 fake_cfg 移除 data_dir）
                rc_rst, out_rst, err_rst = _run_cli(["--data-dir", str(dst_dir), "data-dir", "reset", "--json"])
                self.assertEqual(rc_rst, 0, err_rst)
                self.assertTrue(json.loads(out_rst)["ok"])
                self.assertNotIn("data_dir", json.loads(fake_cfg.read_text(encoding="utf-8")))

                # import-legacy
                _run_cli(["--data-dir", str(legacy_dir), "add", "OldAcc", "--id", "old_acc1"])
                target_import = self.tmp_path / "fresh_import"
                rc_imp, out_imp, err_imp = _run_cli(
                    ["--data-dir", str(target_import), "data-dir", "import-legacy", str(legacy_dir), "--json"]
                )
                self.assertEqual(rc_imp, 0, err_imp)
                self.assertTrue(json.loads(out_imp)["copied_db"])
                rc_chk, out_chk, _ = _run_cli(["--data-dir", str(target_import), "ls", "--json"])
                self.assertEqual(rc_chk, 0)
                self.assertEqual([a["id"] for a in json.loads(out_chk)["accounts"]], ["old_acc1"])
        finally:
            cfg_mod.DATA_DIR, cfg_mod.PROFILES_DIR, cfg_mod.DB_PATH = orig_globals

    def test_backup_portable_and_inventory_roundtrip(self) -> None:
        # 构造带密码、TOTP、护栏与代理预设的源库
        rc_a, _, err_a = _run_cli(
            self.base_args
            + [
                "add",
                "VaultUser",
                "--id",
                "vu1",
                "--email",
                "vault@example.com",
                "--totp-secret",
                "JBSWY3DPEHPK3PXP",
                "--password-stdin",
                "--json",
            ],
            stdin_text="VaultPass#2027\n",
        )
        self.assertEqual(rc_a, 0, err_a)
        _run_cli(self.base_args + ["guard", "set", "vu1", "--readonly", "on", "--domains", "github.com"])
        _run_cli(self.base_args + ["proxy", "save", "SG", "http://u:p@127.0.0.1:7891"])

        ghub_file = self.tmp_path / "backup.ghub"
        # export via --passphrase-env
        rc_exp, out_exp, err_exp = _run_cli(
            self.base_args + ["backup", "export", str(ghub_file), "--passphrase-env", "TEST_GHUB_PASS", "--json"],
            env_overrides={"TEST_GHUB_PASS": "StrongBackupPass!"},
        )
        self.assertEqual(rc_exp, 0, err_exp)
        self.assertTrue(ghub_file.is_file())
        self.assertNotIn("StrongBackupPass!", out_exp)
        self.assertNotIn("VaultPass#2027", ghub_file.read_text(encoding="utf-8"))

        # import 错误口令应失败且不回显口令
        dst_data = self.tmp_path / "restored_data"
        rc_bad, out_bad, _ = _run_cli(
            ["--data-dir", str(dst_data), "backup", "import", str(ghub_file), "--passphrase-stdin", "--json"],
            stdin_text="WrongPassPhrase!\n",
        )
        self.assertEqual(rc_bad, 2)
        self.assertNotIn("WrongPassPhrase!", out_bad)

        # import via --passphrase-stdin 正确还原
        rc_imp, out_imp, err_imp = _run_cli(
            ["--data-dir", str(dst_data), "backup", "import", str(ghub_file), "--mode", "replace", "--passphrase-stdin", "--json"],
            stdin_text="StrongBackupPass!\n",
        )
        self.assertEqual(rc_imp, 0, err_imp)
        imp_res = json.loads(out_imp)
        self.assertEqual(imp_res["accounts"], 1)
        self.assertEqual(imp_res["proxy_profiles"], 1)

        ctx2 = AppContext.build(db_path=dst_data / "vault.db")
        try:
            self.assertEqual(ctx2.accounts.get_account_secrets("vu1")["password"], "VaultPass#2027")
            self.assertTrue(ctx2.accounts.get_account("vu1")["ai_readonly"])
        finally:
            ctx2.db.dispose()

        # export-inventory / import-inventory（100% 脱敏）
        inv_file = self.tmp_path / "inventory.json"
        rc_ie, out_ie, err_ie = _run_cli(self.base_args + ["backup", "export-inventory", str(inv_file), "--json"])
        self.assertEqual(rc_ie, 0, err_ie)
        inv_raw = inv_file.read_text(encoding="utf-8")
        self.assertNotIn("VaultPass#2027", inv_raw)
        self.assertNotIn("JBSWY3DPEHPK3PXP", inv_raw)
        self.assertEqual(json.loads(out_ie)["accounts"], 1)

        inv_dst = self.tmp_path / "inv_dst"
        rc_ii, out_ii, err_ii = _run_cli(["--data-dir", str(inv_dst), "backup", "import-inventory", str(inv_file), "--json"])
        self.assertEqual(rc_ii, 0, err_ii)
        self.assertEqual(json.loads(out_ii)["created"], 1)

    def test_install_mcp_aliases_uvx_print_all_detected_and_macos_paths(self) -> None:
        # 1) 仅 Antigravity 支持一键写入解析；其他客户端返回 --prompt 提示
        self.assertEqual(resolve_client_key("antigravity"), "antigravity_json")
        self.assertEqual(resolve_client_key("agy"), "antigravity_json")
        self.assertEqual(resolve_client_key("antigravity_json"), "antigravity_json")
        with self.assertRaises(ValueError):
            resolve_client_key("cursor")
        with self.assertRaises(ValueError):
            resolve_client_key("unknown_ai_ide")

        # 2) --prompt --uvx 输出可直接发给其他 AI 的完整项目与 MCP 说明
        rc_prompt, out_prompt, err_prompt = _run_cli(["install-mcp", "--prompt", "--uvx", "--json"])
        self.assertEqual(rc_prompt, 0, err_prompt)
        prompt_data = json.loads(out_prompt)
        self.assertTrue(prompt_data["ok"])
        self.assertEqual(prompt_data["command"], "uvx")
        self.assertEqual(prompt_data["args"], ["--from", "handoff-browser", "handoff-mcp"])
        self.assertIn("【一、项目说明】", prompt_data["ai_prompt"])
        self.assertIn("uvx", prompt_data["ai_prompt"])
        self.assertIn("browser_navigate", prompt_data["ai_prompt"])

        # 3) --print --uvx 不改写任何文件；非 Antigravity 名称友好回退为 ai_prompt
        rc_pr, out_pr, err_pr = _run_cli(["install-mcp", "cursor", "--print", "--uvx", "--json"])
        self.assertEqual(rc_pr, 0, err_pr)
        pr_data = json.loads(out_pr)
        self.assertEqual(pr_data["client"], "ai_prompt")
        self.assertEqual(pr_data["command"], "uvx")
        self.assertEqual(pr_data["args"], ["--from", "handoff-browser", "handoff-mcp"])
        self.assertIn("uvx", pr_data["snippet"])

        # 4) 默认列表模式与 --all-detected（隔离 home/appdata，仅覆盖 Antigravity）
        iso_home = self.tmp_path / "iso_home"
        iso_appdata = self.tmp_path / "iso_appdata"
        (iso_home / ".gemini" / "config").mkdir(parents=True)
        # 预置旧条目检验非破坏合并与自动备份
        (iso_home / ".gemini" / "config" / "mcp_config.json").write_text(
            json.dumps({"mcpServers": {"other": {"command": "echo", "args": []}}}),
            encoding="utf-8",
        )

        orig_detect = detect_installed_clients
        from hub.mcp.installer import install_mcp_config_for_client as orig_install

        def _iso_detect(*_a: Any, **_kw: Any) -> list[dict[str, Any]]:
            return orig_detect(home_dir=iso_home, appdata_dir=iso_appdata)

        def _iso_install(client: str, **kw: Any) -> dict[str, Any]:
            return orig_install(client, home_dir=iso_home, appdata_dir=iso_appdata, **kw)

        with (
            patch("hub.mcp.installer.detect_installed_clients", side_effect=_iso_detect),
            patch("hub.mcp.installer.install_mcp_config_for_client", side_effect=_iso_install),
        ):
            rc_ls, out_ls, err_ls = _run_cli(["install-mcp", "--json"])
            self.assertEqual(rc_ls, 0, err_ls)
            ls_clients = json.loads(out_ls)["clients"]
            self.assertEqual(len(ls_clients), len(SUPPORTED_CLIENTS))
            self.assertEqual(ls_clients[0]["client"], "antigravity_json")
            self.assertTrue(ls_clients[0]["detected"])

            rc_all, out_all, err_all = _run_cli(["install-mcp", "--all-detected", "--uvx", "--json"])
            self.assertEqual(rc_all, 0, err_all)
            all_res = json.loads(out_all)
            self.assertTrue(all_res["ok"])
            self.assertEqual(all_res["installed"], 1)

        agy_cfg = json.loads((iso_home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertIn("other", agy_cfg["mcpServers"])
        self.assertEqual(agy_cfg["mcpServers"]["handoff"]["command"], "uvx")
        self.assertEqual(agy_cfg["mcpServers"]["handoff"]["args"], ["--from", "handoff-browser", "handoff-mcp"])
        self.assertTrue((iso_home / ".gemini" / "config" / "mcp_config.json.handoff.bak").is_file())

    def test_web_server_live_on_temp_port_18429_and_clean_shutdown(self) -> None:
        """真实启动 handoff web 到临时端口 18429，校验 / token 注入、/api/health 与优雅退出。"""
        import uvicorn

        orig_server_cls = uvicorn.Server
        holder: dict[str, Any] = {}

        class _CapturingServer(orig_server_cls):
            def __init__(self, config: Any) -> None:
                super().__init__(config)
                holder["server"] = self

        result_holder: dict[str, Any] = {}

        def _worker() -> None:
            with patch("uvicorn.Server", _CapturingServer):
                rc, out, err = _run_cli(
                    self.base_args + ["web", "--port", str(TEST_WEB_PORT), "--no-open", "--strict-port", "--json"]
                )
            result_holder["rc"] = rc
            result_holder["out"] = out
            result_holder["err"] = err

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        try:
            ready = False
            health_json: dict[str, Any] = {}
            for _ in range(50):
                try:
                    resp = httpx.get(f"http://127.0.0.1:{TEST_WEB_PORT}/api/health", trust_env=False, timeout=0.4)
                    if resp.status_code == 200:
                        health_json = resp.json()
                        ready = True
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            self.assertTrue(ready, f"handoff web failed to start on {TEST_WEB_PORT}: {result_holder}")
            self.assertTrue(health_json.get("ok"))
            self.assertEqual(health_json.get("app"), "handoff")
            self.assertEqual(Path(health_json["data_dir"]).resolve(), self.data_dir.resolve())

            idx = httpx.get(f"http://127.0.0.1:{TEST_WEB_PORT}/", trust_env=False, timeout=2.0)
            self.assertEqual(idx.status_code, 200)
            m = re.search(r'<meta\s+name="handoff-token"\s+content="([^"]+)"', idx.text)
            self.assertIsNotNone(m)

            asset = httpx.get(f"http://127.0.0.1:{TEST_WEB_PORT}/js/main.js", trust_env=False, timeout=2.0)
            self.assertEqual(asset.status_code, 200)
        finally:
            srv = holder.get("server")
            if srv is not None:
                srv.should_exit = True
            t.join(timeout=8.0)

        self.assertFalse(t.is_alive(), "handoff web thread did not shut down cleanly")
        self.assertEqual(result_holder.get("rc"), 0, result_holder.get("err"))
        # 端口必须已干净释放
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            self.assertNotEqual(s.connect_ex(("127.0.0.1", TEST_WEB_PORT)), 0)


class PackagingMetadataAndIsolationTests(unittest.TestCase):
    """PyPI 元数据、可选依赖拆分、冷启动导入隔离、桌面缺失降级与 CI 工作流校验。"""

    def test_pyproject_dependency_split_scripts_and_web_assets(self) -> None:
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        proj = data["project"]
        self.assertEqual(proj["name"], "handoff-browser")
        self.assertEqual(proj["version"], __version__)

        core_deps = "\n".join(proj["dependencies"]).lower()
        for forbidden in ("pywebview", "pystray", "pillow"):
            self.assertNotIn(forbidden, core_deps)

        desktop_deps = "\n".join(proj["optional-dependencies"]["desktop"]).lower()
        for required in ("pywebview", "pystray", "pillow"):
            self.assertIn(required, desktop_deps)

        self.assertEqual(proj["scripts"]["handoff"], "hub.cli:main")
        self.assertEqual(proj["scripts"]["handoff-mcp"], "hub.mcp.__main__:main")

        st = data["tool"]["setuptools"]
        for pkg in ("hub.cli", "hub.core", "hub._web"):
            self.assertIn(pkg, st["packages"])
        self.assertEqual(st["package-dir"]["hub._web"], "web")

        # 核验 pyproject.toml 的 hub._web package-data 规则覆盖 web/ 下所有文件
        patterns = st["package-data"]["hub._web"]
        web_root = REPO_ROOT / "web"
        all_web_files = [p.relative_to(web_root) for p in web_root.rglob("*") if p.is_file()]
        self.assertGreater(len(all_web_files), 20)
        matched_files: set[Path] = set()
        for pat in patterns:
            for p in web_root.glob(pat):
                if p.is_file():
                    matched_files.add(p.relative_to(web_root))
        missing = sorted(p.as_posix() for p in set(all_web_files) - matched_files)
        self.assertEqual(missing, [], f"web/ 文件未被 package-data 覆盖: {missing}")

    def test_cold_start_import_isolation_in_subprocess(self) -> None:
        code = (
            "import sys, hub.cli; "
            "hub.cli.build_parser(); "
            "from hub.core.context import AppContext; "
            "forbidden = ('fastapi', 'uvicorn', 'webview', 'pystray', 'PIL'); "
            "loaded = [m for m in forbidden if m in sys.modules]; "
            "assert not loaded, f'Unexpected cold-start imports: {loaded}'; "
            "print('OK')"
        )
        res = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "OK")

    def test_desktop_missing_deps_exits_cleanly_and_honors_data_dir(self) -> None:
        from hub.desktop.main import run_desktop

        err_buf = io.StringIO()
        with (
            patch("hub.desktop.main._missing_desktop_deps", return_value=["pywebview", "pystray", "Pillow"]),
            redirect_stderr(err_buf),
        ):
            rc = run_desktop(["--port", str(TEST_WEB_PORT)])
        self.assertEqual(rc, 1)
        self.assertIn("handoff-browser[desktop]", err_buf.getvalue())
        self.assertIn("handoff web", err_buf.getvalue())

        # 验证 handoff --data-dir <tmp> desktop 会将 data_dir 传给桌面启动层
        with tempfile.TemporaryDirectory() as tmp:
            custom_dir = Path(tmp) / "desk_data"
            captured: dict[str, Any] = {}

            def _fake_run_desktop(argv: list[str], **kwargs: Any) -> int:
                captured["argv"] = argv
                captured["env"] = os.environ.get("HANDOFF_DATA_DIR")
                captured["kwargs"] = kwargs
                return 0

            with patch("hub.desktop.main.run_desktop", side_effect=_fake_run_desktop):
                rc_d, _, err_d = _run_cli(["--data-dir", str(custom_dir), "desktop", "--port", str(TEST_WEB_PORT), "--no-tray"])
            self.assertEqual(rc_d, 0, err_d)
            self.assertEqual(Path(captured["env"]).resolve(), custom_dir.resolve())

    def test_pyinstaller_spec_and_ci_workflows(self) -> None:
        spec_text = (REPO_ROOT / "installer" / "Handoff.spec").read_text(encoding="utf-8")
        self.assertIn('"hub.core.context"', spec_text)
        self.assertIn("handoff-mcp", spec_text)
        self.assertNotIn("handoff-cli", spec_text)

        cli_spec_text = (REPO_ROOT / "installer" / "HandoffCLI.spec").read_text(encoding="utf-8")
        self.assertIn('"hub.cli.__main__"', cli_spec_text)
        self.assertIn('name="handoff"', cli_spec_text)
        self.assertIn('name="handoff-cli"', cli_spec_text)
        for excluded in ('"webview"', '"pystray"', '"PIL"', '"mcp.cli"'):
            self.assertIn(excluded, cli_spec_text)

        rel_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn('.[desktop]', rel_yml)
        self.assertIn("unittest discover", rel_yml)
        self.assertIn("Handoff.exe", rel_yml)
        self.assertIn("handoff-mcp.exe", rel_yml)
        for needle in (
            "web/app.js",
            "web/i18n.js",
            "web/js",
            "build-cli:",
            "windows-x64",
            "macos-arm64",
            "macos-x64",
            "linux-x64",
            "installer/build_cli.py",
            "SHA256SUMS.txt",
        ):
            self.assertIn(needle, rel_yml)

        pypi_yml = (REPO_ROOT / ".github" / "workflows" / "publish-pypi.yml").read_text(encoding="utf-8")
        for needle in (
            "python -m build",
            "twine check",
            "ubuntu-latest",
            "macos-latest",
            "windows-latest",
            "resolve_web_dir",
            "id-token: write",
            "pypa/gh-action-pypi-publish",
        ):
            self.assertIn(needle, pypi_yml)

    def test_frozen_cli_mcp_launch_spec_and_build_cli_helpers(self) -> None:
        import importlib.util
        from hub.mcp.installer import resolve_mcp_launch_spec

        build_cli_path = REPO_ROOT / "installer" / "build_cli.py"
        spec = importlib.util.spec_from_file_location("handoff_build_cli_test", build_cli_path)
        assert spec is not None and spec.loader is not None
        build_cli_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_cli_mod)
        detect_target_triple = build_cli_mod.detect_target_triple
        default_archive_name = build_cli_mod.default_archive_name

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1) 独立 CLI 二进制（旁边没有 handoff-mcp 伴生程序）-> 必须带 ["mcp"]
            cli_bin = tmp_path / ("handoff.exe" if os.name == "nt" else "handoff")
            cli_bin.write_bytes(b"")
            cmd, args = resolve_mcp_launch_spec(frozen=True, executable=str(cli_bin))
            self.assertEqual(Path(cmd).resolve(), cli_bin.resolve())
            self.assertEqual(args, ["mcp"])

            # 2) 独立 handoff-mcp 二进制 -> 无参数
            mcp_only_dir = tmp_path / "mcp_only"
            mcp_only_dir.mkdir()
            mcp_bin = mcp_only_dir / ("handoff-mcp.exe" if os.name == "nt" else "handoff-mcp")
            mcp_bin.write_bytes(b"")
            cmd2, args2 = resolve_mcp_launch_spec(frozen=True, executable=str(mcp_bin))
            self.assertEqual(Path(cmd2).resolve(), mcp_bin.resolve())
            self.assertEqual(args2, [])

            # 3) 桌面端目录存在伴生 handoff-mcp -> 优先返回伴生程序且无参数
            desk_dir = tmp_path / "desktop"
            desk_dir.mkdir()
            desk_bin = desk_dir / ("Handoff.exe" if os.name == "nt" else "Handoff")
            sib_mcp = desk_dir / ("handoff-mcp.exe" if os.name == "nt" else "handoff-mcp")
            desk_bin.write_bytes(b"")
            sib_mcp.write_bytes(b"")
            cmd3, args3 = resolve_mcp_launch_spec(frozen=True, executable=str(desk_bin))
            self.assertEqual(Path(cmd3).resolve(), sib_mcp.resolve())
            self.assertEqual(args3, [])

        self.assertEqual(detect_target_triple("Windows", "AMD64"), "windows-x64")
        self.assertEqual(detect_target_triple("Darwin", "arm64"), "macos-arm64")
        self.assertEqual(detect_target_triple("Darwin", "x86_64"), "macos-x64")
        self.assertEqual(detect_target_triple("Linux", "x86_64"), "linux-x64")
        self.assertEqual(default_archive_name("windows-x64"), "handoff-cli-windows-x64.zip")
        self.assertEqual(default_archive_name("macos-arm64"), "handoff-cli-macos-arm64.tar.gz")
        self.assertEqual(default_archive_name("linux-x64"), "handoff-cli-linux-x64.tar.gz")

    def test_install_scripts_syntax_and_contracts(self) -> None:
        import shutil

        ps1_path = REPO_ROOT / "scripts" / "install.ps1"
        sh_path = REPO_ROOT / "scripts" / "install.sh"
        self.assertTrue(ps1_path.is_file(), "scripts/install.ps1 must exist")
        self.assertTrue(sh_path.is_file(), "scripts/install.sh must exist")

        ps1_text = ps1_path.read_text(encoding="utf-8")
        for needle in (
            "SHA256SUMS.txt",
            "handoff-cli-windows-x64.zip",
            "-LocalArchive",
            "-Version",
            "-Uninstall",
            "-PurgeData",
            r"Programs\HandoffCLI",
            "WM_SETTINGCHANGE",
            "Environment",
            "DoNotExpandEnvironmentNames",
            "Get-FileHash",
        ):
            self.assertIn(needle, ps1_text)
        # 避免 iex 执行时因 exit 关闭用户当前终端
        self.assertNotRegex(ps1_text, r"(?m)^\s*exit\s+\d+")

        sh_bytes = sh_path.read_bytes()
        self.assertNotIn(b"\r\n", sh_bytes, "scripts/install.sh must use LF line endings")
        sh_text = sh_bytes.decode("utf-8")
        for needle in (
            "SHA256SUMS.txt",
            "--local-archive",
            "--version",
            "--uninstall",
            "--purge-data",
            ".local/share/handoff-cli",
            ".local/bin",
            "macos-arm64",
            "macos-x64",
            "linux-x64",
        ):
            self.assertIn(needle, sh_text)

        # Windows / 有 PowerShell 时校验 install.ps1 AST 语法零错误
        ps_exe = shutil.which("pwsh") or shutil.which("powershell")
        if ps_exe:
            ast_cmd = (
                "$errs = $null; "
                f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1_path}', [ref]$null, [ref]$errs); "
                "if ($errs.Count -gt 0) { $errs | ForEach-Object { Write-Error $_.ToString() }; exit 1 }"
            )
            res = subprocess.run([ps_exe, "-NoProfile", "-Command", ast_cmd], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"install.ps1 AST parse failed: {res.stderr}\n{res.stdout}")

        # 有 POSIX sh 时校验 install.sh 语法
        sh_exe = shutil.which("sh")
        if sh_exe:
            res_sh = subprocess.run([sh_exe, "-n", str(sh_path)], capture_output=True, text=True, check=False)
            self.assertEqual(res_sh.returncode, 0, f"install.sh syntax check failed: {res_sh.stderr}")


if __name__ == "__main__":
    unittest.main()
