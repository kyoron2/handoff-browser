"""Handoff v2 一键真实 E2E + 前后端契约 + CLI 黑盒 + ui-probe（桌面+窄屏）全流程验收脚本。

安全保障：
- 严格使用独立临时数据目录（HANDOFF_DATA_DIR）与隔离保留端口（默认 18311）；
- 绝不触碰用户真实浏览器配置、生产数据库或默认端口 18420；
- 结束时（无论成败）强制释放临时 Web 进程并清理临时数据目录。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 18311


def _run_cmd(
    cmd: list[str],
    *,
    cwd: Path = REPO_ROOT,
    env: dict[str, str] | None = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _run_python_suites(py: str, env: dict[str, str]) -> list[dict[str, Any]]:
    suites = [
        "tests/test_hub.py",
        "tests/test_mcp_and_features.py",
        "tests/test_cli_and_pypi.py",
        "tests/test_v2_upgrade_and_hitl.py",
    ]
    results: list[dict[str, Any]] = []
    for rel in suites:
        proc = _run_cmd([py, rel], env=env)
        m = re.search(r"Ran\s+(\d+)\s+tests?", proc.stderr + "\n" + proc.stdout)
        count = int(m.group(1)) if m else 0
        results.append(
            {
                "suite": rel,
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "tests_run": count,
                "tail": (proc.stderr or proc.stdout).strip().splitlines()[-4:],
            }
        )
    return results


def _run_cli_blackbox(py: str, env: dict[str, str], tmp_data_dir: Path) -> list[dict[str, Any]]:
    """子进程黑盒验证 CLI --help、HITL 子命令与错误退出码一致性。"""
    base = [py, "-m", "hub.cli", "--data-dir", str(tmp_data_dir)]
    cases: list[tuple[str, list[str], int]] = [
        ("root_help", [py, "-m", "hub.cli", "--help"], 0),
        ("hitl_help", [py, "-m", "hub.cli", "hitl", "--help"], 0),
        ("open_help", [py, "-m", "hub.cli", "open", "--help"], 0),
        ("cli_add_account", [*base, "add", "CLIProbe", "--id", "cliprobe1", "--email", "cli@example.com", "--json"], 0),
        ("cli_hitl_add_rule", [*base, "hitl", "add-rule", "支付确认", "--type", "click_keyword", "--pattern", "支付,删除", "--json"], 0),
        ("cli_hitl_rules", [*base, "hitl", "rules", "--json"], 0),
        ("cli_not_found_rc3", [*base, "show", "nonexistent_acc", "--json"], 3),
        ("cli_usage_rc2", [*base, "guard", "--json"], 2),
    ]
    checks: list[dict[str, Any]] = []
    for name, cmd, expect_rc in cases:
        proc = _run_cmd(cmd, env=env, timeout=30)
        checks.append(
            {
                "name": name,
                "ok": proc.returncode == expect_rc,
                "expected_rc": expect_rc,
                "actual_rc": proc.returncode,
                "stdout_head": (proc.stdout or "").strip()[:180],
                "stderr_head": (proc.stderr or "").strip()[:180],
            }
        )
    return checks


def _wait_for_server(base_url: str, timeout: float = 15.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with httpx.Client(trust_env=False, timeout=1.0) as client:
                r = client.get(f"{base_url}/api/health")
                if r.status_code == 200 and r.json().get("app") == "handoff":
                    idx = client.get(f"{base_url}/")
                    m = re.search(r'<meta\s+name="handoff-token"\s+content="([^"]+)"', idx.text)
                    if m:
                        return m.group(1)
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"临时 Handoff 服务未能在 {timeout}s 内就绪：{base_url}")


def _seed_live_ui_data(base_url: str, token: str, data_dir: Path) -> dict[str, Any]:
    """通过真实 API + 隔离数据库播种账号、2FA、代理预设、剧本、租约、审计与待审批 HITL 卡片。"""
    headers = {"X-Handoff-Token": token}
    with httpx.Client(base_url=base_url, headers=headers, trust_env=False, timeout=10.0) as client:
        # 1) 代理预设（含 direct）
        p1 = client.post("/api/proxy-profiles", json={"name": "本地直连预设", "proxy_url": "direct", "note": "直连测试"}).json()["profile"]
        # 2) 两个账号（带 2FA、标签、备注、常用直达链接）
        a1 = client.post(
            "/api/accounts",
            json={
                "id": "e2e_stripe",
                "label": "Stripe 财务主号",
                "email": "billing@example.com",
                "app_url": "https://dashboard.stripe.com",
                "tags": ["财务", "AI托管"],
                "notes": "高危付款需人工二次审批",
                "pinned": True,
                "totp_secret": "JBSWY3DPEHPK3PXP",
                "proxy_profile_id": p1["id"],
                "quick_urls": [{"label": "Payments", "url": "https://dashboard.stripe.com/payments"}],
            },
        ).json()["account"]
        a2 = client.post(
            "/api/accounts",
            json={
                "id": "e2e_github",
                "label": "GitHub 开发号",
                "email": "dev@example.com",
                "app_url": "https://github.com/org",
                "tags": ["开发", "工作"],
                "notes": "日常 PR 审阅与只读巡检",
            },
        ).json()["account"]
        # 3) 情景组
        client.post("/api/workspace-sets", json={"name": "早间巡检组", "account_ids": [a1["id"], a2["id"]]})
        # 4) 操作剧本
        client.post(
            f"/api/accounts/{a1['id']}/playbooks",
            json={
                "name": "账单对账巡检",
                "site": "dashboard.stripe.com",
                "description": "只读导出昨日交易汇总",
                "content": "1. 打开 Payments 页面\n2. 仅读取汇总数字，不执行退款或打款",
            },
        )
        # 5) HITL 审批规则 + 实时待审批请求卡片
        rule = client.post(
            "/api/hitl/rules",
            json={
                "name": "财务付款与删除确认",
                "account_id": a1["id"],
                "domain_pattern": "stripe.com",
                "action_type": "click_keyword",
                "match_pattern": "支付,付款,删除,退款",
                "timeout_sec": 300,
            },
        ).json()["rule"]
        approval = client.post(
            "/api/hitl/approvals",
            json={
                "account_id": a1["id"],
                "tool_name": "browser_click",
                "args": {"element": "确认支付订单 $499.00", "ref": "e42"},
                "current_url": "https://dashboard.stripe.com/payments",
            },
        ).json()["approval"]

    # 6) 写入一条活跃租约与一条已拦截审计日志（用于核验驾驶舱活跃占用与拦截计数）
    from hub.core.context import AppContext

    ctx = AppContext.build(db_path=data_dir / "vault.db")
    try:
        ctx.ai_guard.acquire_lease(a2["id"], "e2e-agent", "ClaudeCode(e2e)", "browser_snapshot", ttl_seconds=300)
        ctx.ai_guard.append_audit(
            account_id=a1["id"],
            account_label=a1["label"],
            tool_name="request_login",
            action_type="core",
            status="blocked",
            detail="域名「evil.example」不在允许白名单内",
            duration_ms=12.0,
        )
    finally:
        ctx.db.dispose()

    return {"accounts": [a1["id"], a2["id"]], "rule_id": rule["id"], "approval_id": approval["id"]}


def _run_ui_probe(yaml_path: Path, base_url: str, out_dir: Path) -> dict[str, Any]:
    ui_probe_bin = shutil.which("ui-probe.cmd") or shutil.which("ui-probe") or "ui-probe"
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        ui_probe_bin,
        "run",
        str(yaml_path),
        "--url",
        base_url,
        "--out",
        str(out_dir),
        "--json",
        "--fail-on-error",
    ]
    proc = _run_cmd(cmd, timeout=180)
    parsed: dict[str, Any] = {}
    raw_out = (proc.stdout or "").strip()
    if raw_out:
        try:
            parsed = json.loads(raw_out)
        except ValueError:
            parsed = {"raw_stdout": raw_out[-1000:]}
    return {
        "scenario": yaml_path.name,
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "result": parsed,
        "stderr": (proc.stderr or "").strip()[-800:],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Handoff v2 一键真实测试套与 ui-probe 全流程验收")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"临时隔离测试端口（默认 {DEFAULT_PORT}）")
    parser.add_argument("--out-dir", default="", help="ui-probe 输出根目录（留空使用临时目录）")
    parser.add_argument("--skip-ui-probe", action="store_true", help="仅运行后端/契约/CLI 自动化测试")
    args = parser.parse_args()

    py = sys.executable
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)

    py_suites = _run_python_suites(py, env)

    cli_tmp = Path(tempfile.mkdtemp(prefix="handoff_cli_bb_"))
    try:
        cli_checks = _run_cli_blackbox(py, env, cli_tmp)
    finally:
        shutil.rmtree(cli_tmp, ignore_errors=True)

    ui_results: list[dict[str, Any]] = []
    if not args.skip_ui_probe:
        probe_root = Path(args.out_dir).resolve() if args.out_dir else Path(tempfile.mkdtemp(prefix="handoff_uiprobe_out_"))
        probe_root.mkdir(parents=True, exist_ok=True)
        srv_data_dir = Path(tempfile.mkdtemp(prefix="handoff_e2e_data_"))
        base_url = f"http://127.0.0.1:{args.port}"
        srv_proc = subprocess.Popen(
            [py, "-m", "hub.cli", "--data-dir", str(srv_data_dir), "web", "--port", str(args.port), "--no-open", "--strict-port"],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            token = _wait_for_server(base_url, timeout=18.0)
            _seed_live_ui_data(base_url, token, srv_data_dir)
            ui_results.append(_run_ui_probe(REPO_ROOT / "tests/ui_probe/handoff_e2e_desktop.yaml", base_url, probe_root / "desktop"))
            ui_results.append(_run_ui_probe(REPO_ROOT / "tests/ui_probe/handoff_e2e_narrow.yaml", base_url, probe_root / "narrow"))
        finally:
            if srv_proc.poll() is None:
                srv_proc.terminate()
                try:
                    srv_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    srv_proc.kill()
            shutil.rmtree(srv_data_dir, ignore_errors=True)

    all_ok = (
        all(r["ok"] for r in py_suites)
        and all(c["ok"] for c in cli_checks)
        and all(u["ok"] for u in ui_results)
    )
    summary = {
        "ok": all_ok,
        "port": args.port,
        "python_suites": py_suites,
        "cli_blackbox": cli_checks,
        "ui_probe": ui_results,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
