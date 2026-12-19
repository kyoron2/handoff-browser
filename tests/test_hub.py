"""End-to-end verification tests for Google Account Hub."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import hub.cli as cli_mod
import hub.launcher as launcher_mod
import hub.router as router_mod
import hub.server as server_mod
import hub.store as store_mod
from hub.dpapi import decrypt_portable_bundle, dpapi_decrypt, dpapi_encrypt, encrypt_portable_bundle
from hub.flclash import (
    generate_flclash_multiport_js,
    generate_flclash_multiport_yaml,
    generate_flclash_override_js,
    generate_flclash_yaml_rules,
)
from hub.launcher import BrowserLauncher, build_agent_snippets, detect_browsers
from hub.server import create_server
from hub.store import VaultStore
from hub.totp import generate_totp, normalize_totp_secret


def _api_req(
    base: str,
    path: str,
    token: str,
    *,
    method: str = "GET",
    payload: Any = None,
    extra_headers: dict[str, str] | None = None,
) -> urllib.request.Request:
    headers: dict[str, str] = {"X-Handoff-Token": token}
    data: bytes | None = None
    if payload is not None:
        data = payload if isinstance(payload, (bytes, bytearray)) else json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    return urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)


def test_dpapi_and_portable() -> None:
    secret = "P@ssw0rd-中文-!#$"
    enc = dpapi_encrypt(secret)
    assert enc != secret
    assert dpapi_decrypt(enc) == secret

    bundle = encrypt_portable_bundle({"hello": "world", "n": 42}, "StrongPass123")
    dec = decrypt_portable_bundle(bundle, "StrongPass123")
    assert dec == {"hello": "world", "n": 42}

    try:
        decrypt_portable_bundle(bundle, "WrongPass")
        raise AssertionError("Should fail on wrong passphrase")
    except ValueError:
        pass


def test_totp() -> None:
    # RFC 6238 / Google Authenticator standard Base32 test
    sec = normalize_totp_secret("otpauth://totp/Google:test@gmail.com?secret=JBSWY3DPEHPK3PXP&issuer=Google")
    assert sec == "JBSWY3DPEHPK3PXP"
    info = generate_totp(sec)
    assert len(str(info["code"])) == 6
    assert 1 <= int(info["remaining"]) <= 30


def test_store_and_http_api() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test_vault.db"
        store = VaultStore(db_path=db_path)
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            tok = server.api_token

            # 1. Create account via API
            req = _api_req(
                base,
                "/api/accounts",
                tok,
                method="POST",
                payload={
                    "label": "测试主号",
                    "email": "demo@gmail.com",
                    "tier": "hot",
                    "browser": "edge",
                    "password": "my-secret-password",
                    "totp_secret": "JBSWY3DPEHPK3PXP",
                    "backup_codes": "12345678\n87654321",
                    "extra_keys": "GEMINI_API_KEY=abc",
                },
            )
            with urllib.request.urlopen(req) as resp:
                created = json.loads(resp.read().decode("utf-8"))
            assert created["email"] == "demo@gmail.com"
            assert created["has_password"] is True
            assert created["has_totp"] is True
            acc_id = created["id"]

            # 2. Check /api/state
            with urllib.request.urlopen(_api_req(base, "/api/state", tok)) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            assert len(st["accounts"]) == 1
            assert st["accounts"][0]["id"] == acc_id

            # 3. Check secrets endpoint
            with urllib.request.urlopen(_api_req(base, f"/api/accounts/{acc_id}/secrets", tok)) as resp:
                sec = json.loads(resp.read().decode("utf-8"))
            assert sec["password"] == "my-secret-password"
            assert len(sec["totp"]["code"]) == 6

            # 4. Check FlClash rules
            with urllib.request.urlopen(_api_req(base, "/api/flclash/rules", tok)) as resp:
                rules = json.loads(resp.read().decode("utf-8"))
            assert "DOMAIN-SUFFIX,accounts.google.com" in rules["js"]
            assert "DOMAIN-SUFFIX,google.com" in rules["yaml"]

            # 5. Export & import into fresh store
            bundle = store.export_portable("SyncPass999")
            store2 = VaultStore(db_path=Path(tmp) / "test_vault2.db")
            res = store2.import_portable(bundle, "SyncPass999")
            assert res == {"imported": 1, "updated": 0}
            accs2 = store2.list_accounts()
            assert accs2[0]["email"] == "demo@gmail.com"
            assert store2.get_account_secrets(accs2[0]["id"])["password"] == "my-secret-password"

            # 6. Check homepage HTML loads and injects handoff-token meta
            with urllib.request.urlopen(f"{base}/") as resp:
                html = resp.read().decode("utf-8")
                assert "text/html" in resp.headers.get("Content-Type", "")
            assert "Handoff" in html
            assert f'name="handoff-token" content="{tok}"' in html

            # 7. Check POST /api/accounts/<id>/stop (when not running)
            stop_req = _api_req(base, f"/api/accounts/{acc_id}/stop", tok, method="POST", payload=b"{}")
            with urllib.request.urlopen(stop_req) as resp:
                stop_res = json.loads(resp.read().decode("utf-8"))
            assert stop_res == {"ok": True, "stopped": False, "account_id": acc_id}

            # 8. Check POST /api/accounts/<missing>/stop returns 400
            bad_stop_req = _api_req(base, "/api/accounts/nonexistent123/stop", tok, method="POST", payload=b"{}")
            try:
                urllib.request.urlopen(bad_stop_req)
                raise AssertionError("Expected 400 for missing account stop")
            except urllib.error.HTTPError as err:
                assert err.code == 400
        finally:
            server.shutdown()


def test_static_asset_serving_and_traversal() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        fake_web = tmp_path / "web"
        fake_web.mkdir()
        (fake_web / "index.html").write_text("<html><title>Hub</title></html>", encoding="utf-8")
        (fake_web / "styles.css").write_text("body { color: #fff; }", encoding="utf-8")
        (fake_web / "app.js").write_text("console.log('ok');", encoding="utf-8")
        (fake_web / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        (tmp_path / "secret.txt").write_text("do-not-leak", encoding="utf-8")

        orig_web_dir = server_mod.WEB_DIR
        server_mod.WEB_DIR = fake_web
        store = VaultStore(db_path=tmp_path / "vault.db")
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            for url_path, expected_mime, expected_body in (
                ("/", "text/html; charset=utf-8", "<title>Hub</title>"),
                ("/index.html", "text/html; charset=utf-8", "<title>Hub</title>"),
                ("/styles.css", "text/css; charset=utf-8", "body { color: #fff; }"),
                ("/app.js", "application/javascript; charset=utf-8", "console.log('ok');"),
                ("/favicon.svg", "image/svg+xml; charset=utf-8", "<svg"),
            ):
                with urllib.request.urlopen(f"{base}{url_path}") as resp:
                    assert resp.status == 200
                    assert resp.headers.get("Content-Type") == expected_mime
                    assert expected_body in resp.read().decode("utf-8")

            # Missing static file -> 404
            try:
                urllib.request.urlopen(f"{base}/does-not-exist.js")
                raise AssertionError("Expected 404 for missing static asset")
            except urllib.error.HTTPError as err:
                assert err.code == 404

            # Path traversal attempts -> 403
            for bad_path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/%5csecret.txt"):
                try:
                    urllib.request.urlopen(f"{base}{bad_path}")
                    raise AssertionError(f"Expected 403 for traversal {bad_path}")
                except urllib.error.HTTPError as err:
                    assert err.code == 403
        finally:
            server.shutdown()
            server_mod.WEB_DIR = orig_web_dir


def test_official_login_detect_finish_and_cancel() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        fake_profiles = tmp_path / "profiles"
        fake_profiles.mkdir()

        orig_launcher_profiles = launcher_mod.PROFILES_DIR
        orig_store_profiles = store_mod.PROFILES_DIR
        launcher_mod.PROFILES_DIR = fake_profiles
        store_mod.PROFILES_DIR = fake_profiles

        store = VaultStore(db_path=tmp_path / "vault.db")
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            tok = server.api_token

            # Case 1: Preferences detection
            p1 = "profprefs001"
            d1 = fake_profiles / p1 / "Default"
            d1.mkdir(parents=True)
            (d1 / "Preferences").write_text(
                json.dumps({"account_info": [{"email": "prefs.user@gmail.com", "full_name": "Prefs User"}]}),
                encoding="utf-8",
            )
            with urllib.request.urlopen(_api_req(base, f"/api/official-login/poll/{p1}", tok)) as resp:
                poll1 = json.loads(resp.read().decode("utf-8"))
            assert poll1["detected"] is True
            assert poll1["email"] == "prefs.user@gmail.com"
            assert poll1["name"] == "Prefs User"
            assert poll1["running"] is False

            # Case 2: Gmail History detection
            p2 = "profgmail002"
            d2 = fake_profiles / p2 / "Default"
            d2.mkdir(parents=True)
            conn = sqlite3.connect(str(d2 / "History"))
            conn.execute("CREATE TABLE urls (url TEXT, title TEXT, last_visit_time INTEGER)")
            conn.execute(
                "INSERT INTO urls VALUES (?, ?, ?)",
                ("https://mail.google.com/mail/u/0/#inbox", "收件箱 - alice.work@gmail.com - Gmail", 100),
            )
            conn.commit()
            conn.close()
            with urllib.request.urlopen(_api_req(base, f"/api/official-login/poll/{p2}", tok)) as resp:
                poll2 = json.loads(resp.read().decode("utf-8"))
            assert poll2["detected"] is True
            assert poll2["email"] == "alice.work@gmail.com"
            assert poll2["has_session"] is True

            # Case 3: myaccount.google.com History detection
            p3 = "profmyacc003"
            d3 = fake_profiles / p3 / "Default"
            d3.mkdir(parents=True)
            conn = sqlite3.connect(str(d3 / "History"))
            conn.execute("CREATE TABLE urls (url TEXT, title TEXT, last_visit_time INTEGER)")
            conn.execute(
                "INSERT INTO urls VALUES (?, ?, ?)",
                ("https://myaccount.google.com/", "Google 账号 - bob.dev@gmail.com", 200),
            )
            conn.commit()
            conn.close()
            with urllib.request.urlopen(_api_req(base, f"/api/official-login/poll/{p3}", tok)) as resp:
                poll3 = json.loads(resp.read().decode("utf-8"))
            assert poll3["detected"] is True
            assert poll3["email"] == "bob.dev@gmail.com"
            assert poll3["has_session"] is True

            # Finish official login for p1 -> creates account (201)
            fin_req = _api_req(base, "/api/official-login/finish", tok, method="POST", payload={"profile_id": p1, "browser": "edge"})
            with urllib.request.urlopen(fin_req) as resp:
                assert resp.status == 201
                acc1 = json.loads(resp.read().decode("utf-8"))
            assert acc1["id"] == p1
            assert acc1["email"] == "prefs.user@gmail.com"
            assert acc1["label"] == "Prefs User"

            # Repeat finish is idempotent (200)
            fin_req2 = _api_req(base, "/api/official-login/finish", tok, method="POST", payload={"profile_id": p1})
            with urllib.request.urlopen(fin_req2) as resp:
                assert resp.status == 200
                acc1_again = json.loads(resp.read().decode("utf-8"))
            assert acc1_again["id"] == p1

            # Cancel unsaved profile p2 -> removes profile directory
            cancel_req = _api_req(base, "/api/official-login/cancel", tok, method="POST", payload={"profile_id": p2})
            with urllib.request.urlopen(cancel_req) as resp:
                cancel_res = json.loads(resp.read().decode("utf-8"))
            assert cancel_res["ok"] is True
            assert not (fake_profiles / p2).exists()

            # Cancel already-saved profile p1 -> must NOT delete saved profile dir
            cancel_saved_req = _api_req(base, "/api/official-login/cancel", tok, method="POST", payload={"profile_id": p1})
            with urllib.request.urlopen(cancel_saved_req) as resp:
                assert json.loads(resp.read().decode("utf-8"))["ok"] is True
            assert (fake_profiles / p1).exists()
        finally:
            server.shutdown()
            launcher_mod.PROFILES_DIR = orig_launcher_profiles
            store_mod.PROFILES_DIR = orig_store_profiles


def test_browsers_and_flclash_gen() -> None:
    browsers = detect_browsers()
    assert browsers["edge"] or browsers["chrome"], "Neither Edge nor Chrome found"
    js = generate_flclash_override_js("Google-固定节点", "美国-01")
    yaml_str = generate_flclash_yaml_rules("Google-固定节点")
    assert "Google-固定节点" in js
    assert "Google-固定节点" in yaml_str


def test_cdp_snippets_and_endpoint_and_cli() -> None:
    # 1. Test build_agent_snippets
    snippets = build_agent_snippets(
        "http://127.0.0.1:19222",
        "ws://127.0.0.1:19222/devtools/browser/abc",
        "Work Main",
    )
    assert "claude mcp add handoff-work-main -- npx -y @playwright/mcp@latest --cdp-endpoint http://127.0.0.1:19222" == snippets["claude_code"]
    pw_cfg = json.loads(snippets["playwright_mcp"])
    assert pw_cfg["mcpServers"]["handoff-work-main"]["args"][-1] == "http://127.0.0.1:19222"
    dt_cfg = json.loads(snippets["chrome_devtools_mcp"])
    assert "--browserUrl" in dt_cfg["mcpServers"]["handoff-work-main"]["args"]
    assert 'connect_over_cdp("http://127.0.0.1:19222")' in snippets["playwright_py"]

    # 2. Test POST /api/accounts/<id>/cdp & /api/state cdp fields (mocked launch)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        store = VaultStore(db_path=tmp_path / "vault.db")
        launcher = BrowserLauncher(store)
        acc = store.create_account({"label": "AgentWork", "email": "agent@gmail.com", "tier": "hot"})

        def _fake_launch(account_id: str, mode: str = "normal", target_url=None, enable_cdp: bool = False):
            assert account_id == acc["id"]
            assert enable_cdp is True
            return {
                "account_id": account_id,
                "pid": 12345,
                "mode": mode,
                "reused": False,
                "proxy": "http://127.0.0.1:7890",
                "profile_dir": str(tmp_path / account_id),
                "cdp_port": 19234,
                "cdp_http": "http://127.0.0.1:19234",
                "cdp_ws": "ws://127.0.0.1:19234/devtools/browser/test",
                "message": "CDP / MCP 桥接已就绪 (127.0.0.1:19234)",
            }

        launcher.launch = _fake_launch  # type: ignore[method-assign]
        launcher.running_cdp_ports = lambda force=False: {acc["id"]: 19234}  # type: ignore[method-assign]

        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            tok = server.api_token
            req = _api_req(base, f"/api/accounts/{acc['id']}/cdp", tok, method="POST", payload=b"{}")
            with urllib.request.urlopen(req) as resp:
                assert resp.status == 200
                cdp_res = json.loads(resp.read().decode("utf-8"))
            assert cdp_res["ok"] is True
            assert cdp_res["cdp_port"] == 19234
            assert cdp_res["cdp_http"] == "http://127.0.0.1:19234"
            assert cdp_res["cdp_ws"] == "ws://127.0.0.1:19234/devtools/browser/test"
            assert set(cdp_res["snippets"].keys()) == {
                "claude_code",
                "playwright_mcp",
                "chrome_devtools_mcp",
                "playwright_py",
            }

            with urllib.request.urlopen(_api_req(base, "/api/state", tok)) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            assert st["accounts"][0]["cdp_port"] == 19234
            assert st["accounts"][0]["cdp_http"] == "http://127.0.0.1:19234"
        finally:
            server.shutdown()

    # 3. Test ghub CLI parser & subcommands (isolated from real data/vault.db)
    parser = cli_mod.build_parser()
    assert parser.parse_args(["ls"]).command == "ls"
    assert parser.parse_args(["up", "demo", "--cdp"]).cdp is True
    assert parser.parse_args(["cdp", "demo", "--ws"]).ws is True
    assert parser.parse_args(["mcp", "demo", "--client", "claude-code"]).client == "claude-code"
    assert parser.parse_args(["proxy", "flclash", "--format", "yaml"]).format == "yaml"

    import io
    from contextlib import redirect_stdout

    with tempfile.TemporaryDirectory() as cli_tmp:
        iso_db = Path(cli_tmp) / "cli_vault.db"
        with mock.patch.object(cli_mod, "VaultStore", lambda: VaultStore(db_path=iso_db)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_mod.main(["proxy", "flclash", "--format", "yaml"])
            assert rc == 0
            assert "DOMAIN-SUFFIX,accounts.google.com" in buf.getvalue()

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_mod.main(["ls", "--json"])
            assert rc2 == 0
            assert json.loads(buf2.getvalue()) == []


def test_oauth_router_matching_state_and_cli() -> None:
    patterns = (
        "# comment line\n"
        "accounts.google.com/o/oauth2\n"
        "accounts.google.com/v3/signin\n"
        "accounts.google.com/ServiceLogin\n"
    )
    assert router_mod.url_matches_patterns(
        "https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=http%3A%2F%2F127.0.0.1%3A54321%2Fcallback",
        patterns,
    ) is True
    assert router_mod.url_matches_patterns("https://ACCOUNTS.GOOGLE.COM/ServiceLogin?continue=...", patterns) is True
    assert router_mod.url_matches_patterns("https://github.com/openai/codex", patterns) is False
    assert router_mod.url_matches_patterns("https://example.com/# comment line", patterns) is False
    assert router_mod.url_matches_patterns("", patterns) is False

    # Verify /api/state exposes router_registered and router settings
    with tempfile.TemporaryDirectory() as tmp:
        store = VaultStore(db_path=Path(tmp) / "vault.db")
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(_api_req(f"http://127.0.0.1:{port}", "/api/state", server.api_token)) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            assert isinstance(st["router_registered"], bool)
            assert st["settings"]["router_fallback_browser"] == "edge"
            assert "accounts.google.com/o/oauth2" in st["settings"]["router_patterns"]
        finally:
            server.shutdown()

    # Verify ghub router --status CLI (read-only, isolated from repo data/vault.db)
    import io
    from contextlib import redirect_stdout

    with tempfile.TemporaryDirectory() as cli_tmp:
        iso_db = Path(cli_tmp) / "router_vault.db"
        with mock.patch.object(cli_mod, "VaultStore", lambda: VaultStore(db_path=iso_db)):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_mod.main(["router", "--status"])
            assert rc == 0
            out = buf.getvalue()
            assert "Router registered (HKCU):" in out
            assert "Fallback browser:" in out


def test_native_webview_and_window_show_endpoint() -> None:
    try:
        import webview  # noqa: F401
    except ImportError:
        webview = None
    if webview is not None:
        assert hasattr(webview, "create_window")
        assert hasattr(webview, "start")

    ico_path = server_mod.WEB_DIR / "app.ico"
    assert ico_path.exists() and ico_path.stat().st_size > 1000

    called = {"count": 0}

    def _on_show() -> None:
        called["count"] += 1

    with tempfile.TemporaryDirectory() as tmp:
        store = VaultStore(db_path=Path(tmp) / "vault.db")
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0, on_show_window=_on_show)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            req = _api_req(f"http://127.0.0.1:{port}", "/api/window/show", server.api_token, method="POST", payload=b"{}")
            with urllib.request.urlopen(req) as resp:
                assert resp.status == 200
                data = json.loads(resp.read().decode("utf-8"))
            assert data == {"ok": True, "shown": True}
            assert called["count"] == 1
        finally:
            server.shutdown()


def test_multiport_flclash_and_cloud_folder_sync() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        sync_dir = tmp_path / "OneDriveSync"
        store = VaultStore(db_path=tmp_path / "vault1.db")
        launcher = BrowserLauncher(store)
        a1 = store.create_account({"label": "美区主号", "email": "us@gmail.com", "tier": "hot", "password": "pw1"})
        a2 = store.create_account({"label": "日区备号", "email": "jp@gmail.com", "tier": "cold", "password": "pw2"})

        # 1. Pure multiport generator checks
        js_mp = generate_flclash_multiport_js([a1, a2], base_port=17890)
        yaml_mp = generate_flclash_multiport_yaml([a1, a2], base_port=17890)
        assert "17891" in js_mp and "17892" in js_mp
        assert "Google-美区主号" in js_mp and "Google-日区备号" in js_mp
        assert "listeners:" in yaml_mp and "port: 17891" in yaml_mp

        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            tok = server.api_token

            # 2. GET /api/flclash/rules includes multiport fields
            with urllib.request.urlopen(_api_req(base, "/api/flclash/rules", tok)) as resp:
                rules = json.loads(resp.read().decode("utf-8"))
            assert "multiport_js" in rules and "multiport_yaml" in rules
            assert len(rules["assignments"]) == 2

            # 3. POST /api/flclash/assign-ports updates accounts' proxy_url
            req = _api_req(base, "/api/flclash/assign-ports", tok, method="POST", payload={"base_port": 17890})
            with urllib.request.urlopen(req) as resp:
                ap_res = json.loads(resp.read().decode("utf-8"))
            assert ap_res["ok"] is True
            assert store.get_account(a1["id"])["proxy_url"] == "http://127.0.0.1:17891"
            assert store.get_account(a2["id"])["proxy_url"] == "http://127.0.0.1:17892"

            # 4. Cloud-folder sync config + push + auto-push + pull into fresh store
            cfg_req = _api_req(
                base,
                "/api/sync/config",
                tok,
                method="POST",
                payload={
                    "sync_folder": str(sync_dir),
                    "sync_auto": True,
                    "passphrase": "CloudSyncPass123",
                },
            )
            with urllib.request.urlopen(cfg_req) as resp:
                cfg_res = json.loads(resp.read().decode("utf-8"))
            assert cfg_res["ok"] is True
            assert cfg_res["sync_configured"] is True
            assert cfg_res["sync_has_passphrase"] is True

            # Verify sync_passphrase_enc is NEVER exposed in /api/state
            with urllib.request.urlopen(_api_req(base, "/api/state", tok)) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            assert st["sync_configured"] is True
            assert "sync_passphrase_enc" not in st["settings"]

            # Push to sync folder
            push_req = _api_req(base, "/api/sync/push", tok, method="POST", payload=b"{}")
            with urllib.request.urlopen(push_req) as resp:
                push_res = json.loads(resp.read().decode("utf-8"))
            assert push_res["ok"] is True
            assert (sync_dir / "vault_sync.ghub").exists()

            # Auto-push when creating a 3rd account via API
            add_req = _api_req(
                base,
                "/api/accounts",
                tok,
                method="POST",
                payload={"label": "欧区号", "email": "eu@gmail.com", "password": "pw3"},
            )
            with urllib.request.urlopen(add_req) as resp:
                assert resp.status == 201

            # Pull into a brand-new VaultStore and verify all 3 accounts + secrets arrived
            store2 = VaultStore(db_path=tmp_path / "vault2.db")
            pull_res = store2.sync_pull(folder=str(sync_dir), passphrase="CloudSyncPass123")
            assert pull_res["ok"] is True
            assert pull_res["imported"] == 3
            emails2 = {a["email"] for a in store2.list_accounts()}
            assert emails2 == {"us@gmail.com", "jp@gmail.com", "eu@gmail.com"}

            # 5. CLI parser includes mcp-server
            assert cli_mod.build_parser().parse_args(["mcp-server"]).command == "mcp-server"
        finally:
            server.shutdown()


def test_pinned_tags_migration_pin_endpoint_and_portable() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / "legacy_vault.db"

        # 1. Simulate legacy DB lacking pinned and tags columns
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE accounts (
                id TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                email TEXT NOT NULL,
                tier TEXT NOT NULL DEFAULT 'cold',
                browser TEXT NOT NULL DEFAULT 'edge',
                proxy_url TEXT NOT NULL DEFAULT '',
                app_url TEXT NOT NULL DEFAULT 'https://mail.google.com',
                color TEXT NOT NULL DEFAULT '#3b82f6',
                notes TEXT NOT NULL DEFAULT '',
                password_enc TEXT NOT NULL DEFAULT '',
                totp_secret_enc TEXT NOT NULL DEFAULT '',
                backup_codes_enc TEXT NOT NULL DEFAULT '',
                extra_keys_enc TEXT NOT NULL DEFAULT '',
                last_launched_at REAL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO accounts (id, label, email, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("legacy000001", "LegacyAcc", "legacy@gmail.com", 100.0, 100.0),
        )
        conn.commit()
        conn.close()

        # VaultStore should auto-migrate without losing existing row
        store = VaultStore(db_path=db_path)
        legacy_acc = store.get_account("legacy000001")
        assert legacy_acc is not None
        assert legacy_acc["pinned"] is False
        assert legacy_acc["tags"] == []

        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"
            tok = server.api_token

            # 2. POST /api/accounts with pinned & noisy tags -> normalized
            create_req = _api_req(
                base,
                "/api/accounts",
                tok,
                method="POST",
                payload={
                    "label": "DevMain",
                    "email": "dev@github.com",
                    "pinned": True,
                    "tags": ["  工作 ", "AI", "", "工作", "开发  "],
                },
            )
            with urllib.request.urlopen(create_req) as resp:
                assert resp.status == 201
                acc = json.loads(resp.read().decode("utf-8"))
            assert acc["pinned"] is True
            assert acc["tags"] == ["工作", "AI", "开发"]
            acc_id = acc["id"]

            # 3. PUT /api/accounts/<id> updating tags & pinned
            put_req = _api_req(
                base,
                f"/api/accounts/{acc_id}",
                tok,
                method="PUT",
                payload={"tags": ["Google", "AI", "Google"], "pinned": False},
            )
            with urllib.request.urlopen(put_req) as resp:
                updated = json.loads(resp.read().decode("utf-8"))
            assert updated["pinned"] is False
            assert updated["tags"] == ["Google", "AI"]

            # 4. POST /api/accounts/<id>/pin (no body -> toggle False -> True -> False)
            pin_toggle1 = _api_req(base, f"/api/accounts/{acc_id}/pin", tok, method="POST", payload=b"{}")
            with urllib.request.urlopen(pin_toggle1) as resp:
                p1 = json.loads(resp.read().decode("utf-8"))
            assert p1["pinned"] is True

            pin_explicit = _api_req(base, f"/api/accounts/{acc_id}/pin", tok, method="POST", payload={"pinned": False})
            with urllib.request.urlopen(pin_explicit) as resp:
                p2 = json.loads(resp.read().decode("utf-8"))
            assert p2["pinned"] is False

            pin_explicit_true = _api_req(base, f"/api/accounts/{acc_id}/pin", tok, method="POST", payload={"pinned": True})
            with urllib.request.urlopen(pin_explicit_true) as resp:
                p3 = json.loads(resp.read().decode("utf-8"))
            assert p3["pinned"] is True

            # 5. Export & import preserves pinned and tags
            bundle = store.export_portable("PinTagsPass123")
            store2 = VaultStore(db_path=tmp_path / "vault_copy.db")
            res = store2.import_portable(bundle, "PinTagsPass123")
            assert res == {"imported": 2, "updated": 0}
            by_email = {a["email"]: a for a in store2.list_accounts()}
            assert by_email["dev@github.com"]["pinned"] is True
            assert by_email["dev@github.com"]["tags"] == ["Google", "AI"]
            assert by_email["legacy@gmail.com"]["pinned"] is False
            assert by_email["legacy@gmail.com"]["tags"] == []

            # 6. Legacy .ghub bundle without pinned/tags imports cleanly
            legacy_bundle = encrypt_portable_bundle(
                {
                    "exported_at": 123.0,
                    "settings": {},
                    "accounts": [{"label": "OldExport", "email": "old@gmail.com", "tier": "cold"}],
                },
                "OldPass123",
            )
            store3 = VaultStore(db_path=tmp_path / "vault_old_import.db")
            res3 = store3.import_portable(legacy_bundle, "OldPass123")
            assert res3 == {"imported": 1, "updated": 0}
            old_acc = store3.list_accounts()[0]
            assert old_acc["pinned"] is False
            assert old_acc["tags"] == []
        finally:
            server.shutdown()


def test_security_hardening_regressions() -> None:
    """Regressions for P0/P1 hardening: API auth/Host/Origin/Content-Type, URL/PS injection, clear-cache, HANDOFF_DATA_DIR."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        store = VaultStore(db_path=tmp_path / "vault.db")
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        tok = server.api_token
        assert isinstance(tok, str) and len(tok) >= 32
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{port}"

            # 1. GET / and /index.html inject handoff-token meta + no-store
            for page in ("/", "/index.html"):
                with urllib.request.urlopen(f"{base}{page}") as resp:
                    assert resp.status == 200
                    assert "no-store" in (resp.headers.get("Cache-Control") or "")
                    body = resp.read().decode("utf-8")
                    assert f'name="handoff-token" content="{tok}"' in body

            # 2. Missing or wrong X-Handoff-Token -> 403
            for bad_headers in ({}, {"X-Handoff-Token": "wrong-token"}):
                req = urllib.request.Request(f"{base}/api/state", headers=bad_headers)
                try:
                    urllib.request.urlopen(req)
                    raise AssertionError(f"Expected 403 for headers {bad_headers}")
                except urllib.error.HTTPError as err:
                    assert err.code == 403

            # 3. Bad Host (DNS rebinding) -> 403
            bad_host_req = urllib.request.Request(
                f"{base}/api/state",
                headers={"Host": f"evil.example:{port}", "X-Handoff-Token": tok},
            )
            try:
                urllib.request.urlopen(bad_host_req)
                raise AssertionError("Expected 403 for non-loopback Host header")
            except urllib.error.HTTPError as err:
                assert err.code == 403

            # 4. Bad Origin -> 403; matching Origin -> 200
            bad_origin_req = _api_req(base, "/api/state", tok, extra_headers={"Origin": "https://evil.example"})
            try:
                urllib.request.urlopen(bad_origin_req)
                raise AssertionError("Expected 403 for cross-origin request")
            except urllib.error.HTTPError as err:
                assert err.code == 403

            good_origin_req = _api_req(base, "/api/state", tok, extra_headers={"Origin": f"http://127.0.0.1:{port}"})
            with urllib.request.urlopen(good_origin_req) as resp:
                assert resp.status == 200

            # 5. Non-JSON Content-Type on POST with body -> 415
            bad_ct_req = urllib.request.Request(
                f"{base}/api/accounts",
                data=b'{"label":"x","email":"x@y.com"}',
                headers={"X-Handoff-Token": tok, "Content-Type": "text/plain"},
                method="POST",
            )
            try:
                urllib.request.urlopen(bad_ct_req)
                raise AssertionError("Expected 415 for non-JSON Content-Type")
            except urllib.error.HTTPError as err:
                assert err.code == 415

            # 6. /api/settings validation + internal key protection
            for bad_settings in (
                {"flclash_port": "0"},
                {"flclash_port": "70000"},
                {"flclash_port": "not-a-port"},
                {"clipboard_clear_sec": "-1"},
                {"clipboard_clear_sec": "abc"},
            ):
                bad_set_req = _api_req(base, "/api/settings", tok, method="POST", payload=bad_settings)
                try:
                    urllib.request.urlopen(bad_set_req)
                    raise AssertionError(f"Expected 400 for invalid settings {bad_settings}")
                except urllib.error.HTTPError as err:
                    assert err.code == 400

            # Attempt to write internal sync_passphrase_enc via /api/settings must be ignored
            sneaky_req = _api_req(
                base,
                "/api/settings",
                tok,
                method="POST",
                payload={"flclash_port": "7891", "sync_passphrase_enc": "INJECTED"},
            )
            with urllib.request.urlopen(sneaky_req) as resp:
                res_set = json.loads(resp.read().decode("utf-8"))
            assert res_set["flclash_port"] == "7891"
            assert "sync_passphrase_enc" not in res_set
            assert store.get_settings().get("sync_passphrase_enc", "") == ""
        finally:
            server.shutdown()

        # 7. Portable export/import excludes machine-bound sync keys
        store.update_settings(
            {
                "sync_folder": str(tmp_path / "sync"),
                "sync_passphrase_enc": "LOCAL_DPAPI_BLOB",
                "sync_last_at": "123456",
                "flclash_port": "7891",
            }
        )
        bundle = store.export_portable("PortPass123")
        raw_payload = decrypt_portable_bundle(bundle, "PortPass123")
        for key in ("sync_passphrase_enc", "sync_folder", "sync_last_at"):
            assert key not in raw_payload["settings"]

        # 8. Chromium URL argument injection rejection
        for bad_url in (
            "--remote-debugging-port=9222",
            "-incognito",
            "javascript:alert(1)",
            "file:///C:/Windows/win.ini",
            "https://example.com\r\n--evil",
        ):
            try:
                launcher_mod.validate_browser_url(bad_url)
                raise AssertionError(f"Expected ValueError for URL {bad_url!r}")
            except ValueError:
                pass
        assert launcher_mod.validate_browser_url("https://example.com/a") == "https://example.com/a"
        assert launcher_mod.validate_browser_url("about:blank") == "about:blank"
        assert launcher_mod.validate_browser_url("mail.google.com") == "https://mail.google.com"

        # 9. PowerShell single-quote escaping
        evil_email = "a'; Start-Process calc.exe; #\r\n"
        quoted = launcher_mod.ps_quote(evil_email)
        assert "\r" not in quoted and "\n" not in quoted
        assert quoted.startswith("'") and quoted.endswith("'")
        assert "''" in quoted
        ps_script = launcher_mod.build_shortcut_ps_script(
            lnk_path=r"C:\Temp\a'b.lnk",
            target_path=r"C:\Program Files\Edge\msedge.exe",
            description=f"Account ({evil_email})",
        )
        assert "\r" not in ps_script and "\n" not in ps_script
        assert f"$s.Description = {launcher_mod.ps_quote(f'Account ({evil_email})')}; $s.Save()" in ps_script
        assert "$ws.CreateShortcut('C:\\Temp\\a''b.lnk')" in ps_script

        # 10. clear_profile_cache path traversal rejection
        for bad_id in ("../outside", "..\\outside", "a/b", ""):
            try:
                launcher.clear_profile_cache(bad_id)
                raise AssertionError(f"Expected ValueError for clear_profile_cache({bad_id!r})")
            except ValueError:
                pass

        # 11. HANDOFF_DATA_DIR isolates CLI subprocess completely from repo data/vault.db
        env = dict(os.environ)
        env["HANDOFF_DATA_DIR"] = str(tmp_path / "iso_data")
        proc = subprocess.run(
            [sys.executable, "-m", "hub.cli", "ls", "--json"],
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).resolve().parent.parent),
            env=env,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout) == []
        assert (tmp_path / "iso_data" / "vault.db").exists()


def test_optional_email_and_portable_roundtrip() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        store = VaultStore(db_path=tmp_path / "vault.db")
        acc1 = store.create_account({"label": "b站", "email": "", "tags": ["娱乐"]})
        assert acc1["label"] == "b站"
        assert acc1["email"] == ""

        acc2 = store.create_account({"label": "抖音", "email": "old@gmail.com"})
        acc2_updated = store.update_account(acc2["id"], {"email": ""})
        assert acc2_updated["email"] == ""
        assert acc2_updated["label"] == "抖音"

        blob = store.export_portable("pass123456")
        store2 = VaultStore(db_path=tmp_path / "vault2.db")
        res1 = store2.import_portable(blob, "pass123456")
        assert res1["imported"] == 2
        labels = sorted(a["label"] for a in store2.list_accounts())
        assert labels == ["b站", "抖音"]
        assert all(a["email"] == "" for a in store2.list_accounts())

        # Re-importing the same backup updates instead of duplicating no-email accounts
        res2 = store2.import_portable(blob, "pass123456")
        assert res2["imported"] == 0
        assert res2["updated"] == 2
        assert len(store2.list_accounts()) == 2


def test_proxy_validation_and_chromium_normalization() -> None:
    from unittest.mock import patch
    from hub.proxy import format_chromium_proxy_arg, validate_proxy_url

    assert validate_proxy_url("") == ""
    assert validate_proxy_url("   ") == ""
    assert validate_proxy_url("direct") == "direct"
    assert validate_proxy_url(" DIRECT ") == "direct"
    assert validate_proxy_url("http://127.0.0.1:7890") == "http://127.0.0.1:7890"
    assert validate_proxy_url("HTTP://127.0.0.1:7890/") == "http://127.0.0.1:7890"
    assert validate_proxy_url("HTTPS://proxy.example.com:8443") == "https://proxy.example.com:8443"
    assert validate_proxy_url("socks5://127.0.0.1:1080") == "socks5://127.0.0.1:1080"
    assert (
        validate_proxy_url("socks5h://user:pass@10.0.0.2:1080")
        == "socks5h://user:pass@10.0.0.2:1080"
    )
    assert validate_proxy_url("http://[::1]:7890") == "http://[::1]:7890"

    for bad in (
        "ftp://127.0.0.1:21",
        "socks4://127.0.0.1:1080",
        "127.0.0.1:7890",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:abc",
        "http://:7890",
        "http://127.0.0.1:7890/path?x=1",
        "http://127.0.0.1:7890 --evil",
        "javascript:alert(1)",
    ):
        try:
            validate_proxy_url(bad)
            raise AssertionError(f"Expected ValueError for invalid proxy URL: {bad!r}")
        except ValueError:
            pass

    assert format_chromium_proxy_arg("socks5h://127.0.0.1:1080") == "socks5://127.0.0.1:1080"
    assert format_chromium_proxy_arg("SOCKS5H://u:p@1.2.3.4:1080") == "socks5://u:p@1.2.3.4:1080"
    assert format_chromium_proxy_arg("http://127.0.0.1:7890") == "http://127.0.0.1:7890"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        store = VaultStore(db_path=tmp_path / "vault.db")
        launcher = BrowserLauncher(store)

        with patch("hub.launcher.detect_browsers", return_value={"edge": r"C:\Fake\msedge.exe", "chrome": r"C:\Fake\chrome.exe"}):
            # 1. No global default + inherit -> neither --proxy-server nor --no-proxy-server
            acc_inherit = store.create_account({"label": "InheritNoGlobal", "proxy_url": ""})
            args_inherit = launcher._build_args(acc_inherit)
            assert not any(a.startswith("--proxy-server=") for a in args_inherit)
            assert "--no-proxy-server" not in args_inherit

            # 2. Global default configured + inherit -> uses global default
            store.update_settings({"flclash_host": "127.0.0.1", "flclash_port": "7890"})
            args_global = launcher._build_args(acc_inherit)
            assert "--proxy-server=http://127.0.0.1:7890" in args_global
            assert "--no-proxy-server" not in args_global

            # 3. Forced direct overrides global default AND passes --no-proxy-server
            acc_direct = store.create_account({"label": "ForcedDirect", "proxy_url": "DIRECT"})
            assert acc_direct["proxy_url"] == "direct"
            args_direct = launcher._build_args(acc_direct)
            assert "--no-proxy-server" in args_direct
            assert not any(a.startswith("--proxy-server=") for a in args_direct)

            # 4. Custom socks5h:// is normalized to socks5:// for Chromium
            acc_socks = store.create_account({"label": "Socks5hAcc", "proxy_url": "socks5h://127.0.0.1:1080"})
            args_socks = launcher._build_args(acc_socks)
            assert "--proxy-server=socks5://127.0.0.1:1080" in args_socks
            assert "--no-proxy-server" not in args_socks


def test_proxy_crud_credential_preservation_and_http_redaction() -> None:
    import socket

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        store = VaultStore(db_path=tmp_path / "vault.db")
        launcher = BrowserLauncher(store)
        server = create_server(store, launcher, host="127.0.0.1", port=0)
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        tok = server.api_token  # type: ignore[attr-defined]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            # 1. Invalid proxy_url on POST /api/accounts -> 400
            bad_req = _api_req(
                base,
                "/api/accounts",
                tok,
                method="POST",
                payload={"label": "BadProxy", "proxy_url": "ftp://1.2.3.4:21"},
            )
            try:
                urllib.request.urlopen(bad_req)
                raise AssertionError("Expected 400 for invalid proxy_url")
            except urllib.error.HTTPError as err:
                assert err.code == 400

            # 2. Valid authenticated proxy_url -> stored raw in SQLite, redacted in HTTP response
            secret = "SuperSecretProxy99"
            raw_proxy = f"socks5://alice:{secret}@10.0.0.5:1080"
            create_req = _api_req(
                base,
                "/api/accounts",
                tok,
                method="POST",
                payload={"label": "AuthProxyAcc", "email": "auth@example.com", "proxy_url": raw_proxy},
            )
            with urllib.request.urlopen(create_req) as resp:
                assert resp.status == 201
                created_body = resp.read().decode("utf-8")
            assert secret not in created_body
            created = json.loads(created_body)
            assert created["proxy_url"] == "socks5://***@10.0.0.5:1080"
            assert created["proxy_has_auth"] is True
            assert store.get_account(created["id"])["proxy_url"] == raw_proxy

            # 3. GET /api/state redacts proxy_url and sets proxy_has_auth
            with urllib.request.urlopen(_api_req(base, "/api/state", tok)) as resp:
                state_body = resp.read().decode("utf-8")
            assert secret not in state_body
            state = json.loads(state_body)
            assert state["accounts"][0]["proxy_url"] == "socks5://***@10.0.0.5:1080"
            assert state["accounts"][0]["proxy_has_auth"] is True

            # 4. PUT /api/accounts/:id sending redacted proxy_url preserves raw credentials in SQLite
            put_req = _api_req(
                base,
                f"/api/accounts/{created['id']}",
                tok,
                method="PUT",
                payload={"label": "AuthProxyRenamed", "proxy_url": "socks5://***@10.0.0.5:1080"},
            )
            with urllib.request.urlopen(put_req) as resp:
                put_body = resp.read().decode("utf-8")
            assert secret not in put_body
            put_acc = json.loads(put_body)
            assert put_acc["label"] == "AuthProxyRenamed"
            assert put_acc["proxy_url"] == "socks5://***@10.0.0.5:1080"
            assert put_acc["proxy_has_auth"] is True
            assert store.get_account(created["id"])["proxy_url"] == raw_proxy

            # 5. PUT /api/accounts/:id switching to direct clears proxy_has_auth
            put_direct = _api_req(
                base,
                f"/api/accounts/{created['id']}",
                tok,
                method="PUT",
                payload={"proxy_url": "direct"},
            )
            with urllib.request.urlopen(put_direct) as resp:
                direct_acc = json.loads(resp.read().decode("utf-8"))
            assert direct_acc["proxy_url"] == "direct"
            assert direct_acc["proxy_has_auth"] is False
            assert store.get_account(created["id"])["proxy_url"] == "direct"

            # 6. 409 PROXY_UNREACHABLE on launch never leaks loopback proxy credentials
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                dead_port = s.getsockname()[1]
            leak_secret = "LoopbackLeakCheck77"
            store.update_account(
                created["id"],
                {"proxy_url": f"http://bob:{leak_secret}@127.0.0.1:{dead_port}"},
            )
            launch_req = _api_req(
                base,
                f"/api/accounts/{created['id']}/launch",
                tok,
                method="POST",
                payload={},
            )
            try:
                urllib.request.urlopen(launch_req)
                raise AssertionError("Expected 409 PROXY_UNREACHABLE")
            except urllib.error.HTTPError as err:
                assert err.code == 409
                err_body = err.read().decode("utf-8")
                assert leak_secret not in err_body
                err_json = json.loads(err_body)
                assert err_json["code"] == "PROXY_UNREACHABLE"
                assert err_json["proxy"] == f"http://***@127.0.0.1:{dead_port}"
        finally:
            server.shutdown()


def test_proxy_connectivity_and_api_endpoint() -> None:
    import base64
    import http.server
    import socket
    import struct
    from unittest.mock import patch
    from hub.proxy import test_proxy_connectivity

    mock_ip_payload = json.dumps(
        {
            "status": "success",
            "query": "203.0.113.42",
            "country": "美国",
            "regionName": "加利福尼亚",
            "city": "洛杉矶",
            "isp": "Example ISP",
        },
        ensure_ascii=False,
    ).encode("utf-8")

    # 1. Mock IP-API target server
    class _TargetHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(mock_ip_payload)))
            self.end_headers()
            self.wfile.write(mock_ip_payload)

        def log_message(self, fmt: str, *args: object) -> None:
            pass

    target_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TargetHandler)
    target_port = target_srv.server_address[1]
    target_url = f"http://127.0.0.1:{target_port}/json/"
    threading.Thread(target=target_srv.serve_forever, daemon=True).start()

    # 2. Mock HTTP proxy requiring Basic auth (alice:HttpPass88)
    expected_basic = "Basic " + base64.b64encode(b"alice:HttpPass88").decode("ascii")

    class _HttpProxyHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Proxy-Authorization") != expected_basic:
                self.send_response(407)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(mock_ip_payload)))
            self.end_headers()
            self.wfile.write(mock_ip_payload)

        def log_message(self, fmt: str, *args: object) -> None:
            pass

    http_proxy_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HttpProxyHandler)
    http_proxy_port = http_proxy_srv.server_address[1]
    threading.Thread(target=http_proxy_srv.serve_forever, daemon=True).start()

    # 3. Mock SOCKS5 proxy requiring RFC 1929 user/pass auth (bob:SocksPass77)
    socks_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    socks_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    socks_srv.bind(("127.0.0.1", 0))
    socks_srv.listen(8)
    socks_port = socks_srv.getsockname()[1]
    socks_stop = threading.Event()

    def _handle_socks_client(conn: socket.socket) -> None:
        try:
            conn.settimeout(3.0)
            hdr = conn.recv(2)
            if len(hdr) < 2 or hdr[0] != 5:
                return
            methods = conn.recv(hdr[1])
            if 0x02 not in methods:
                conn.sendall(b"\x05\xff")
                return
            conn.sendall(b"\x05\x02")
            av = conn.recv(2)
            ulen = av[1]
            user = conn.recv(ulen)
            plen = conn.recv(1)[0]
            pwd = conn.recv(plen)
            if user != b"bob" or pwd != b"SocksPass77":
                conn.sendall(b"\x01\x01")
                return
            conn.sendall(b"\x01\x00")
            req_hdr = conn.recv(4)
            atyp = req_hdr[3]
            if atyp == 1:
                dst_ip = socket.inet_ntoa(conn.recv(4))
            elif atyp == 3:
                dlen = conn.recv(1)[0]
                dst_ip = conn.recv(dlen).decode("ascii")
            else:
                conn.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            dst_port = struct.unpack("!H", conn.recv(2))[0]
            with socket.create_connection((dst_ip, dst_port), timeout=3.0) as upstream:
                conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + struct.pack("!H", socks_port))
                req_data = conn.recv(4096)
                upstream.sendall(req_data)
                while True:
                    chunk = upstream.recv(4096)
                    if not chunk:
                        break
                    conn.sendall(chunk)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _socks_loop() -> None:
        socks_srv.settimeout(0.2)
        while not socks_stop.is_set():
            try:
                c, _ = socks_srv.accept()
                threading.Thread(target=_handle_socks_client, args=(c,), daemon=True).start()
            except socket.timeout:
                continue
            except OSError:
                break

    threading.Thread(target=_socks_loop, daemon=True).start()

    try:
        # A. Direct probe
        r_direct = test_proxy_connectivity("direct", probe_url=target_url)
        assert r_direct["ok"] is True
        assert r_direct["mode"] == "direct"
        assert r_direct["proxy"] == "direct"
        assert r_direct["ip"] == "203.0.113.42"
        assert isinstance(r_direct["latency_ms"], int) and r_direct["latency_ms"] >= 0

        # B. Unreachable loopback proxy -> PROXY_UNREACHABLE + redacted
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            dead_port = s.getsockname()[1]
        r_dead = test_proxy_connectivity(f"http://u:DeadSecret@{ '127.0.0.1' }:{dead_port}", probe_url=target_url)
        assert r_dead["ok"] is False
        assert r_dead["code"] == "PROXY_UNREACHABLE"
        assert "DeadSecret" not in json.dumps(r_dead, ensure_ascii=False)
        assert r_dead["proxy"] == f"http://***@127.0.0.1:{dead_port}"

        # C. HTTP proxy auth success & failure
        r_http_ok = test_proxy_connectivity(
            f"http://alice:HttpPass88@127.0.0.1:{http_proxy_port}", probe_url=target_url
        )
        assert r_http_ok["ok"] is True
        assert r_http_ok["ip"] == "203.0.113.42"
        assert r_http_ok["proxy"] == f"http://***@127.0.0.1:{http_proxy_port}"
        assert "HttpPass88" not in json.dumps(r_http_ok, ensure_ascii=False)

        r_http_bad = test_proxy_connectivity(
            f"http://alice:WrongPass@127.0.0.1:{http_proxy_port}", probe_url=target_url
        )
        assert r_http_bad["ok"] is False
        assert r_http_bad["code"] == "PROXY_AUTH_FAILED"
        assert "WrongPass" not in json.dumps(r_http_bad, ensure_ascii=False)

        # D. SOCKS5 & SOCKS5H proxy auth success & failure
        for scheme in ("socks5", "socks5h"):
            r_socks_ok = test_proxy_connectivity(
                f"{scheme}://bob:SocksPass77@127.0.0.1:{socks_port}", probe_url=target_url
            )
            assert r_socks_ok["ok"] is True, r_socks_ok
            assert r_socks_ok["ip"] == "203.0.113.42"
            assert r_socks_ok["proxy"] == f"{scheme}://***@127.0.0.1:{socks_port}"
            assert "SocksPass77" not in json.dumps(r_socks_ok, ensure_ascii=False)

        r_socks_bad = test_proxy_connectivity(
            f"socks5://bob:BadSocks@127.0.0.1:{socks_port}", probe_url=target_url
        )
        assert r_socks_bad["ok"] is False
        assert r_socks_bad["code"] == "PROXY_AUTH_FAILED"
        assert "BadSocks" not in json.dumps(r_socks_bad, ensure_ascii=False)

        # E. HTTP API POST /api/proxy/test
        with tempfile.TemporaryDirectory() as tmp:
            store = VaultStore(db_path=Path(tmp) / "vault.db")
            launcher = BrowserLauncher(store)
            acc = store.create_account(
                {
                    "label": "SavedAuthAcc",
                    "proxy_url": f"http://alice:HttpPass88@127.0.0.1:{http_proxy_port}",
                }
            )
            server = create_server(store, launcher, host="127.0.0.1", port=0)
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            tok = server.api_token  # type: ignore[attr-defined]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                # 1. Invalid URL -> 400 INVALID_PROXY_URL
                bad_req = _api_req(
                    base, "/api/proxy/test", tok, method="POST", payload={"proxy_url": "ftp://1.2.3.4:21"}
                )
                try:
                    urllib.request.urlopen(bad_req)
                    raise AssertionError("Expected 400 INVALID_PROXY_URL")
                except urllib.error.HTTPError as err:
                    assert err.code == 400
                    body = json.loads(err.read().decode("utf-8"))
                    assert body["ok"] is False
                    assert body["code"] == "INVALID_PROXY_URL"

                # 2. Redacted URL + account_id resolves saved raw credentials internally
                with patch("hub.proxy.DEFAULT_IP_PROBE_URL", target_url), patch(
                    "hub.server.test_proxy_connectivity",
                    side_effect=lambda u, mode="": test_proxy_connectivity(u, mode=mode, probe_url=target_url),
                ):
                    ok_req = _api_req(
                        base,
                        "/api/proxy/test",
                        tok,
                        method="POST",
                        payload={
                            "proxy_url": f"http://***@127.0.0.1:{http_proxy_port}",
                            "account_id": acc["id"],
                        },
                    )
                    with urllib.request.urlopen(ok_req) as resp:
                        assert resp.status == 200
                        raw_resp = resp.read().decode("utf-8")
                    assert "HttpPass88" not in raw_resp
                    data = json.loads(raw_resp)
                    assert data["ok"] is True
                    assert data["mode"] == "custom"
                    assert data["ip"] == "203.0.113.42"

                    # 3. Empty proxy_url -> direct when no global default, default when configured
                    emp_req = _api_req(base, "/api/proxy/test", tok, method="POST", payload={"proxy_url": ""})
                    with urllib.request.urlopen(emp_req) as resp:
                        d_emp = json.loads(resp.read().decode("utf-8"))
                    assert d_emp["ok"] is True
                    assert d_emp["mode"] == "direct"
                    assert d_emp["proxy"] == "direct"
            finally:
                server.shutdown()
    finally:
        socks_stop.set()
        try:
            socks_srv.close()
        except Exception:
            pass
        http_proxy_srv.shutdown()
        target_srv.shutdown()


def test_reauth_prefers_account_app_url() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = VaultStore(db_path=Path(tmp) / "vault.db")
        launcher = BrowserLauncher(store)
        orig_detect = launcher_mod.detect_browsers
        launcher_mod.detect_browsers = lambda: {"edge": r"C:\fake\msedge.exe", "chrome": r"C:\fake\chrome.exe"}
        try:
            # 1. Account with custom app_url -> reauth opens app_url (not Google ServiceLogin)
            acc_gh = {
                "id": "reauth-gh",
                "email": "dev@example.com",
                "browser": "edge",
                "proxy_url": "",
                "app_url": "https://github.com/login",
            }
            args_gh = launcher._build_args(acc_gh, mode="reauth")
            assert args_gh[-2:] == ["--", "https://github.com/login"], args_gh

            # 2. Explicit target_url overrides app_url
            args_override = launcher._build_args(acc_gh, mode="reauth", target_url="https://x.com/i/flow/login")
            assert args_override[-2:] == ["--", "https://x.com/i/flow/login"], args_override

            # 3. Empty app_url + Gmail -> falls back to Google ServiceLogin
            acc_gmail = {
                "id": "reauth-gmail",
                "email": "alice@gmail.com",
                "browser": "edge",
                "proxy_url": "",
                "app_url": "",
            }
            args_gmail = launcher._build_args(acc_gmail, mode="reauth")
            assert args_gmail[-1].startswith("https://accounts.google.com/ServiceLogin?Email=alice%40gmail.com"), args_gmail

            # 4. Empty app_url + non-Gmail -> falls back to about:blank
            acc_other = {
                "id": "reauth-other",
                "email": "bob@company.io",
                "browser": "edge",
                "proxy_url": "",
                "app_url": "",
            }
            args_other = launcher._build_args(acc_other, mode="reauth")
            assert args_other[-2:] == ["--", "about:blank"], args_other
        finally:
            launcher_mod.detect_browsers = orig_detect


def test_default_data_dir_redirects_site_packages() -> None:
    expected_user_dir = store_mod.default_user_data_dir()

    # 1. Dev checkout / repo root preserves <base_dir>/data
    dev_root = Path(store_mod.BASE_DIR)
    assert store_mod.default_data_dir_for_base(dev_root, frozen=False) == dev_root / "data"

    # 2. Wheel / uv tool installs inside site-packages or dist-packages redirect to OS user data dir
    for pkg_base in (
        Path("/home/alice/.local/share/uv/tools/handoff-browser/lib/python3.12/site-packages"),
        Path(r"C:\Users\alice\AppData\Roaming\uv\tools\handoff-browser\Lib\site-packages"),
        Path("/usr/lib/python3/dist-packages"),
    ):
        resolved = store_mod.default_data_dir_for_base(pkg_base, frozen=False)
        assert resolved == expected_user_dir, f"Expected {expected_user_dir}, got {resolved}"
        lowered_parts = [p.lower() for p in resolved.parts]
        assert "site-packages" not in lowered_parts
        assert "dist-packages" not in lowered_parts


_ALL_TESTS = (
    test_dpapi_and_portable,
    test_totp,
    test_browsers_and_flclash_gen,
    test_store_and_http_api,
    test_static_asset_serving_and_traversal,
    test_official_login_detect_finish_and_cancel,
    test_cdp_snippets_and_endpoint_and_cli,
    test_oauth_router_matching_state_and_cli,
    test_native_webview_and_window_show_endpoint,
    test_multiport_flclash_and_cloud_folder_sync,
    test_pinned_tags_migration_pin_endpoint_and_portable,
    test_security_hardening_regressions,
    test_optional_email_and_portable_roundtrip,
    test_proxy_validation_and_chromium_normalization,
    test_proxy_crud_credential_preservation_and_http_redaction,
    test_proxy_connectivity_and_api_endpoint,
    test_reauth_prefers_account_app_url,
    test_default_data_dir_redirects_site_packages,
)


class TestHubSuite(unittest.TestCase):
    """unittest adapter so `python -m unittest discover` (CI) actually runs every test above."""


def _bind_test(fn):  # type: ignore[no-untyped-def]
    def _method(self: unittest.TestCase) -> None:
        fn()

    _method.__name__ = fn.__name__
    _method.__doc__ = fn.__doc__
    return _method


for _fn in _ALL_TESTS:
    setattr(TestHubSuite, _fn.__name__, _bind_test(_fn))
del _fn


if __name__ == "__main__":
    for _test in _ALL_TESTS:
        _test()
    print("ALL TESTS PASSED!")
