# Advanced Proxy Routing with FlClash / Mihomo (Optional)

If you manage multiple accounts across devices and want to prevent risk-control lockouts caused by frequently switching proxy exit IPs, Handoff includes built-in **FlClash / Mihomo** rule generators.

> This feature is completely optional. If you don't use FlClash or a local proxy, set an account's proxy to `direct` (or leave proxy host/port blank).

---

## Mode 1: Single Fixed-Node Group (Recommended for 1–3 Accounts)

Route all Google/target authentication traffic through one dedicated, stable proxy group while letting your everyday browsing/streaming switch nodes freely.

1. Open **FlClash 分流** in the Handoff desktop app (or run `handoff proxy flclash --format js`).
2. Confirm your local FlClash mixed port (default `7890`) and desired group name (e.g. `Google-固定节点`).
3. Copy the generated **JavaScript Override Script** and paste it into FlClash:
   `Profiles (配置) → Subscription Menu → Override / Script (覆写/脚本) → Save`.
4. In FlClash **Proxies (代理)**, select the same stable exit node inside the new group across all your devices.

---

## Mode 2: Multi-Port Per-Account Listeners (Different Country/IP per Account)

When different accounts need different exit countries (e.g., `work-us` on a US node, `personal-jp` on a Japan node):

1. Open **FlClash 分流 → 多号独立出口模式** in the Handoff desktop app.
2. Click **「一键为所有账号自动分配独立端口」** (assigns `http://127.0.0.1:17891`, `17892`, ... to each account).
3. Copy the generated **Multi-Port JS Override** (or YAML snippet) into FlClash. It creates dedicated Mihomo `listeners` (`mixed` on `127.0.0.1:<port>`) mapped to per-account `select` proxy groups (`Google-<label>`).
4. Select the desired country node for each account's group in FlClash. Each Handoff browser sandbox launches with `--proxy-server=http://127.0.0.1:<port>`, locking its traffic strictly to its assigned exit node.

---

## CLI Reference

```bash
# Print single-node JS override or YAML rules
handoff proxy flclash --format js
handoff proxy flclash --format yaml
```
