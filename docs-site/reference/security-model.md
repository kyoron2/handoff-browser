# 安全模型说明

Handoff Browser 的首要目标是**让 AI 浏览器自动化比直接挂载主力浏览器更安全**。本页透明列出 Handoff 的安全边界、底层加密方式与最新安全加固细节，方便开源用户与安全团队审计。

## 核心安全承诺

### 1. 绝不解密、提取或注入浏览器 Cookie 与密码

- Handoff **从不**解密、导出或跨浏览器注入任何 `Cookies`、`Login Data` 或 `Web Data` 数据库。
- 独立窗口之所以能保留登录态，仅仅是因为 Edge / Chrome 原生运行在各自独立的 `--user-data-dir` 目录（`data/profiles/<account_id>/`）下。
- 使用可选的本地浏览器克隆功能时，系统默认自动跳过 **`Login Data*`**、**`Web Data*`** 与 **`Account Web Data*`** 以及进程锁文件，防止主力浏览器保存的密码和表单支付数据被带入独立窗口。

### 2. 与主力浏览器彻底隔离

- 所有账号运行目录均位于 `data/profiles/<account_id>/`，与你的日常主力浏览器物理隔离。
- 你的主力浏览器（网银、公司内网、个人密码管理器插件）永远不会被开启 CDP，也不会暴露给 AI Agent。

### 3. 登录阶段零 CDP，按需仅监听 `127.0.0.1`

- `handoff login`（纯净官方登录）严格**不附加** `--remote-debugging-port`。
- 只有在你或 MCP 客户端显式要求开启调试时，才会按需为目标账号绑定仅限本机的 CDP 端口（`--remote-debugging-address=127.0.0.1`，默认端口段 `19222–19322`）。
- 桌面端本地服务（默认 `127.0.0.1:18420`）同样仅绑定回环地址，不监听 `0.0.0.0` 或局域网接口，无任何云端后端或遥测上报。

### 4. 本地 API 会话 Token 防护与抗 DNS 重绑定

为防止恶意网页通过跨站请求或 DNS 重绑定攻击调用本地 `127.0.0.1:18420` 接口，本地 HTTP API 实施了多层防护：

- **每次启动随机生成会话 Token**：本地服务启动时生成高熵随机 Token，仅注入到同源首页的 `<meta name="handoff-token">` 中；所有 API 请求必须携带匹配的 `X-Handoff-Token` 请求头并通过常量时间比对校验。
- **Host 与 Origin 严格校验**：拒绝任何非 `127.0.0.1` / `localhost` 的 `Host` 请求头以及跨源 `Origin` 请求。
- **JSON Content-Type 校验**：带请求体的接口严格要求 `application/json`，阻断简单表单类跨站伪造请求。

### 5. 凭据加密、脱敏与最小暴露原则

- **本地静态加密（可选密钥库）**：
  - **Windows**：原生 DPAPI（`CryptProtectData`），绑定当前 Windows 用户上下文。
  - **macOS**：macOS Keychain 托管主密钥 + `AES-256-GCM`。
  - **Linux**：`0600` 仅当前用户可读主密钥文件 + `AES-256-GCM`。
- **便携备份与云盘同步（`.ghub` / `vault_sync.ghub`）**：使用用户自定义口令经 `PBKDF2-HMAC-SHA256` 派生密钥 + `AES-256-GCM` 认证加密。
- **MCP 2FA 最小暴露**：`get_totp` 只返回当前 6 位临时动态码与剩余秒数，原始 TOTP 密钥与密码绝不通过 MCP 输出。
- **代理凭据自动脱敏**：带认证信息的代理地址（如 `http://user:pass@host:port`）在 CLI 列表输出与 MCP 返回给大模型的上下文中，均自动脱敏为 `***@`，杜绝代理密码泄漏。

### 6. Playbooks 操作剧本安全审核

- Handoff 绝不自行执行剧本内的 JavaScript 代码；Playbooks 仅作为只读参考传递给 AI Agent。
- Agent 通过 `save_playbook` 写入的剧本一律标记为 `draft`（未审核草稿），且无法覆盖用户手动编写或已审核（`verified`）的剧本。
- 内置静态风险扫描会自动标记 `document.cookie`、`fetch()`、`XMLHttpRequest`、`WebSocket`、`sendBeacon`、`eval()` / `new Function()`、疑似硬编码密钥及 JS 中的外部域名，并在返回时附加安全提示。

## 安全漏洞反馈

如果你在 Handoff Browser 中发现任何安全问题，请通过 GitHub 仓库的 **Private Security Advisory** 私密渠道报告，切勿在公开 Issue 中直接披露利用细节。
