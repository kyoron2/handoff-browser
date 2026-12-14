# FlClash / Mihomo Preset (Optional)

::: info Completely Optional
If you already use standard HTTP/SOCKS5 proxies or direct connections, you do not need this page. See [Proxy Configuration](/en/guide/proxy) for standard proxy setup.
:::

If you manage multiple accounts across devices and want to avoid account lockouts caused by switching proxy exit IPs, Handoff includes an optional **FlClash / Mihomo** rule generator.

---

## Mode 1: Single Fixed-Node Group (Recommended for 1–3 Accounts)

Route all authentication traffic for your target services through one stable proxy group, while letting your everyday browsing and streaming switch nodes freely.

1. Open **Proxy → FlClash Preset** in the Handoff desktop app (or run `handoff proxy flclash --format js` in the CLI).
2. Confirm your local FlClash mixed port (default `7890`) and proxy group name (for example, `Google-Fixed`).
3. Copy the generated **JavaScript Override Script** and paste it into FlClash:
   `Profiles → Subscription Menu → Override / Script → Save`.
4. In FlClash **Proxies**, select the same stable exit node inside that group across all your devices.

---

## Mode 2: Multi-Port Per-Account Listeners (Different IP per Account)

When different accounts need different exit countries (for example, `work-us` pinned to a US node and `creator-jp` pinned to a Japan node):

1. Open **Proxy → FlClash Preset → Multi-Port Mode** in the desktop app.
2. Click **Auto-Assign Dedicated Ports** to assign local ports (`http://127.0.0.1:17891`, `17892`, …) to each account.
3. Copy the generated **Multi-Port JavaScript Override** (or YAML snippet) into FlClash. It creates dedicated Mihomo `listeners` (`mixed` on `127.0.0.1:<port>`) mapped to per-account `select` groups.
4. Select the desired country node for each account's group in FlClash. Every Handoff isolated window launches with `--proxy-server=http://127.0.0.1:<port>`, locking its traffic strictly to its assigned exit node.

---

## CLI Usage

Generate the single-node rules directly from the terminal:

```bash
# Print JavaScript override script (default)
handoff proxy flclash --format js

# Print YAML routing rules
handoff proxy flclash --format yaml
```
