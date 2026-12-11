"""FlClash (Mihomo) proxy probe and fixed-node Google rule/script generator."""

from __future__ import annotations

import json
import socket
import urllib.request
from typing import Any

GOOGLE_DOMAINS = [
    "accounts.google.com",
    "myaccount.google.com",
    "google.com",
    "googleapis.com",
    "gstatic.com",
    "googleusercontent.com",
    "gmail.com",
    "youtube.com",
    "googlevideo.com",
    "ytimg.com",
    "labs.google",
    "deepmind.com",
    "g.co",
    "withgoogle.com",
    "ai.google.dev",
    "google.dev",
    "firebaseapp.com",
    "googleusercontent.com",
]


def check_flclash_port(host: str = "127.0.0.1", port: int = 7890, timeout: float = 1.0) -> bool:
    """Fast TCP probe to see if FlClash mixed port is listening."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def probe_proxy_exit_ip(host: str = "127.0.0.1", port: int = 7890, timeout: float = 5.0) -> dict[str, Any]:
    """Check current exit IP & region through FlClash proxy."""
    if not check_flclash_port(host, port, timeout=1.0):
        return {"ok": False, "error": f"未检测到 FlClash 监听在 {host}:{port}，请先启动 FlClash"}

    proxy_url = f"http://{host}:{port}"
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )
    req = urllib.request.Request(
        "http://ip-api.com/json/?fields=status,country,regionName,city,isp,query&lang=zh-CN",
        headers={"User-Agent": "GoogleAccountHub/1.0"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("status") == "success":
            return {
                "ok": True,
                "ip": data.get("query", ""),
                "country": data.get("country", ""),
                "region": data.get("regionName", ""),
                "city": data.get("city", ""),
                "isp": data.get("isp", ""),
            }
        return {"ok": False, "error": "IP 查询返回异常"}
    except Exception as exc:
        return {"ok": False, "error": f"通过代理查询出口 IP 失败: {exc}"}


def generate_flclash_override_js(group_name: str = "Google-固定节点", preferred_node: str = "美国-01") -> str:
    """Generate a FlClash / Mihomo JavaScript override script that locks Google to a fixed manual group."""
    unique_domains = list(dict.fromkeys(GOOGLE_DOMAINS))
    rules_js = ",\n".join(f'    "DOMAIN-SUFFIX,{d},{group_name}"' for d in unique_domains)
    safe_group = json.dumps(group_name, ensure_ascii=False)
    safe_node = json.dumps(preferred_node, ensure_ascii=False)

    return f"""// FlClash / Mihomo 覆写脚本：将全部 Google 账号与服务锁死到单一固定节点
// 使用方法（Windows & 手机 FlClash 通用）：
// 1. 打开 FlClash -> 配置(Profiles) -> 点击当前订阅右侧菜单 -> 覆写/脚本(Script)
// 2. 粘贴本脚本并启用
// 3. 去“代理(Proxies)”页，在新增的 {safe_group} 分组里，4 台设备统一手动选中同一个稳定节点（如 {safe_node}）

function main(config) {{
  const GROUP_NAME = {safe_group};
  const PREFERRED = {safe_node};

  const allProxies = (config.proxies || []).map(p => p.name);
  if (allProxies.length === 0) return config;

  // 将首选关键词匹配的节点排到最前面，方便 4 台设备统一选择
  const sorted = [
    ...allProxies.filter(n => PREFERRED && n.includes(PREFERRED)),
    ...allProxies.filter(n => !PREFERRED || !n.includes(PREFERRED)),
  ];

  config["proxy-groups"] = config["proxy-groups"] || [];
  const exists = config["proxy-groups"].some(g => g.name === GROUP_NAME);
  if (!exists) {{
    config["proxy-groups"].unshift({{
      name: GROUP_NAME,
      type: "select", // 手动固定选择，绝不自动测速切节点！
      proxies: sorted,
    }});
  }}

  const googleRules = [
{rules_js}
  ];

  config.rules = [...googleRules, ...(config.rules || [])];
  return config;
}}
"""


def generate_flclash_yaml_rules(group_name: str = "Google-固定节点") -> str:
    """Generate YAML rule lines for FlClash rule override."""
    unique_domains = list(dict.fromkeys(GOOGLE_DOMAINS))
    lines = [
        f"# FlClash 规则覆写（确保先在代理组里手动建好或选定固定分组：{group_name}）",
        "rules:",
    ]
    for d in unique_domains:
        lines.append(f"  - DOMAIN-SUFFIX,{d},{group_name}")
    return "\n".join(lines)


def build_multiport_assignments(
    accounts: list[dict[str, Any]],
    base_port: int = 17890,
) -> list[dict[str, Any]]:
    """Compute deterministic per-account localhost listener ports and Mihomo proxy group names."""
    assignments: list[dict[str, Any]] = []
    used_groups: set[str] = set()
    for idx, acc in enumerate(accounts, start=1):
        port = int(base_port) + idx
        raw_label = str(acc.get("label") or acc.get("id") or f"acc{idx}").strip()
        clean_label = "".join(ch for ch in raw_label if ch not in '"\'\\,\r\n').strip() or f"acc{idx}"
        group = f"Google-{clean_label}"
        if group in used_groups:
            group = f"Google-{clean_label}-{idx}"
        used_groups.add(group)
        assignments.append(
            {
                "id": acc.get("id", ""),
                "label": raw_label,
                "email": acc.get("email", ""),
                "port": port,
                "group": group,
                "proxy_url": f"http://127.0.0.1:{port}",
            }
        )
    return assignments


def generate_flclash_multiport_js(
    accounts: list[dict[str, Any]],
    base_port: int = 17890,
) -> str:
    """Generate a FlClash / Mihomo JS override creating per-account mixed listeners + select proxy groups."""
    assignments = build_multiport_assignments(accounts, base_port=base_port)
    if not assignments:
        assignments = [
            {"id": "demo", "label": "主号1", "email": "", "port": base_port + 1, "group": "Google-主号1", "proxy_url": f"http://127.0.0.1:{base_port + 1}"},
            {"id": "demo2", "label": "备号2", "email": "", "port": base_port + 2, "group": "Google-备号2", "proxy_url": f"http://127.0.0.1:{base_port + 2}"},
        ]
    items_json = json.dumps(
        [{"port": a["port"], "group": a["group"], "label": a["label"]} for a in assignments],
        ensure_ascii=False,
        indent=2,
    )
    return f"""// FlClash / Mihomo 多号独立出口覆写脚本（每号独立监听端口 -> 可锁定不同国家/地区节点）
// 使用方法：
// 1. 在 Google Account Hub 点击「一键为所有账号自动分配独立端口」（每个账号自动写入 127.0.0.1:17891 / 17892...）
// 2. 在 FlClash -> 配置(Profiles) -> 覆写/脚本(Script) 粘贴本脚本并启用
// 3. 在 FlClash「代理(Proxies)」页为每个 Google-<账号> 分组单独选定不同国家/地区的稳定节点

function main(config) {{
  const ACCOUNTS = {items_json};
  const allProxies = (config.proxies || []).map(p => p.name);
  if (allProxies.length === 0) return config;

  config["proxy-groups"] = config["proxy-groups"] || [];
  config.listeners = (config.listeners || []).filter(
    l => !String(l.name || "").startsWith("ghub-")
  );

  for (const item of ACCOUNTS) {{
    if (!config["proxy-groups"].some(g => g.name === item.group)) {{
      config["proxy-groups"].unshift({{
        name: item.group,
        type: "select",
        proxies: allProxies,
      }});
    }}
    config.listeners.push({{
      name: `ghub-${{item.port}}`,
      type: "mixed",
      port: item.port,
      listen: "127.0.0.1",
      proxy: item.group,
    }});
  }}
  return config;
}}
"""


def generate_flclash_multiport_yaml(
    accounts: list[dict[str, Any]],
    base_port: int = 17890,
) -> str:
    """Generate Mihomo YAML listeners + proxy-groups snippet for per-account fixed exit nodes."""
    assignments = build_multiport_assignments(accounts, base_port=base_port)
    if not assignments:
        assignments = [
            {"id": "demo", "label": "主号1", "email": "", "port": base_port + 1, "group": "Google-主号1", "proxy_url": f"http://127.0.0.1:{base_port + 1}"},
        ]
    lines = [
        "# FlClash / Mihomo 多号独立监听端口配置（每号锁定不同国家/节点）",
        "listeners:",
    ]
    for a in assignments:
        lines.extend(
            [
                f"  - name: ghub-{a['port']}",
                "    type: mixed",
                f"    port: {a['port']}",
                "    listen: 127.0.0.1",
                f"    proxy: {a['group']}",
            ]
        )
    lines.append("")
    lines.append("# 并在 proxy-groups 中为每个分组单独选择不同节点：")
    lines.append("proxy-groups:")
    for a in assignments:
        lines.extend(
            [
                f"  - name: {a['group']}",
                "    type: select",
                "    include-all: true",
            ]
        )
    return "\n".join(lines)
