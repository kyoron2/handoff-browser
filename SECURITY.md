# 安全策略与架构承诺

Handoff (`handoff-browser`) 的设计目标是让 AI 浏览器自动化比挂载用户日常主浏览器**更安全**。

## 核心安全保障

1. **绝不解密或提取浏览器 Cookie 与密码**
   - Handoff **从不**解密、提取或传输浏览器 `Cookies`、`Login Data` 或 `Web Data` 数据库。
   - 登录态原生持久化，是因为 Edge/Chrome 直接运行在各自的本地独立 `--user-data-dir` 目录中。

2. **绝不触碰日常主浏览器**
   - 每个账号都隔离在 `data/profiles/<account_id>/` 下。
   - 用户的日常浏览器配置（网银、私人邮箱、密码管理器扩展）永远不会被挂载 CDP 或暴露给 AI Agent。

3. **纯净登录阶段零 CDP（兼容 Chrome 136+ 与 DBSC）**
   - 桌面端发起的纯净登录与 MCP 的 `request_login`（底层调用 `start_clean_login`）严格禁止传入 `--remote-debugging-port` 或任何自动化参数。
   - 仅在用户或受控 MCP 客户端显式启动自动化会话时，才按需开启本机调试端口。

4. **严格绑定本机回环地址（仅限 `127.0.0.1`）**
   - 本地桌面服务后端（默认 `127.0.0.1:18420`）以及每个独立窗口动态分配的 CDP 端口均严格绑定 `127.0.0.1`（`--remote-debugging-address=127.0.0.1`）。
   - 不监听 `0.0.0.0` 或局域网网卡，不存在任何遥测或云端后台。

5. **操作系统原生凭据加密与统一 AI 护栏**
   - 可选存入保险库的敏感信息（密码、TOTP 密钥、备用码、API Key）在落盘前使用系统原生方案加密：
     - **Windows**：原生 DPAPI（`CryptProtectData`，entropy 固定为 `GoogleAccountHub::DPAPI::v1`），绑定当前 Windows 用户。
     - **macOS**：钥匙串主密钥 + AES-256-GCM。
     - **Linux**：`0600` 权限用户专属密钥文件 + AES-256-GCM。
   - MCP 的 `get_totp` 工具**仅**返回当前 6 位临时验证码与剩余秒数，原始密钥与密码永远不会通过 MCP 暴露。
   - 所有 MCP 原生工具与转发 `browser_*` 工具强制经过同一道护栏门禁（独立全局急停开关、单窗口暂停/只读/域名白名单、带 `holder_pid` 活体检测的跨进程租约与审计日志）。
   - 便携备份包 `.ghub` / `handoff_vault_sync.ghub` 使用用户口令通过 PBKDF2-HMAC-SHA256 + AES-256-GCM 加密。

## 漏洞反馈

如发现 Handoff 的安全隐患，请通过 GitHub 私有安全通告（Private Security Advisory）联系维护者，切勿在公开 Issue 中直接披露利用细节。
