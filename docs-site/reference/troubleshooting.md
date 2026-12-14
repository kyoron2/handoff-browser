# 常见问题与排错

本页汇总使用 Handoff Browser 过程中最常遇到的报错与排查方法。

## 1. Chrome 136+ 提示 `DevTools remote debugging requires a non-default data directory`

**原因**：Chrome 136 及同内核 Edge 禁止在主力浏览器默认用户目录开启 `--remote-debugging-port`。

**解决办法**：
- 请始终通过 Handoff 的**独立窗口**启动账号（`handoff up <账号> --cdp` 或通过统一 MCP 的 `open_account`），不要手动给主力浏览器添加调试参数。
- Handoff 会自动为每个账号分配独立的 `data/profiles/<account_id>/` 数据目录，天然绕开默认目录限制。

## 2. 登录 Google / GitHub / X 时提示“此浏览器或应用可能不安全”

**原因**：目标网站检测到了当前浏览器挂载了远程调试（CDP）或自动化标记。

**解决办法**：
1. 先关闭该账号带调试参数的窗口：`handoff down <账号>`。
2. 如果尚未保存账号，使用纯净官方登录：`handoff login <别名>`；如果已保存账号，用**不带 `--cdp` 的普通模式**启动独立窗口完成登录：`handoff up <账号>`（或在桌面端直接点启动，不要勾选 CDP）。
3. 等完整通过密码、Passkey 和二次验证并进入主页后，再按需交给 Agent 或开启 `--cdp` 复用登录态。
4. 如果依然频繁触发风控，请检查是否频繁切换代理出口 IP；建议为该账号绑定稳定的独立代理（参考[通用代理配置](/guide/proxy)或[FlClash 高级预设](/guide/proxy-flclash)）。

## 3. MCP 客户端提示找不到 `handoff` 命令或连接失败

**原因**：AI 客户端（Claude Code / Cursor / Antigravity / Codex）启动子进程时的 `PATH` 环境变量可能未包含你的 Python 虚拟环境，或者你使用的是 Windows 独立 `.exe` 版本。

**解决办法**：
- **Windows 独立打包版用户**：将 MCP 配置中的 `command` 改为本机 `Handoff.exe` 的完整绝对路径（例如 `D:\\Tools\\Handoff\\Handoff.exe`），`args` 保持 `["mcp-server"]`。最省事的方式是在 Handoff 桌面端「**Agent 接入**」面板中点击一键复制，它会自动填入当前可执行文件的真实路径。
- **Python 源码安装用户**：如果安装在 `.venv` 中，可将 `command` 改为虚拟环境内的绝对路径（例如 `E:\\handoff-browser\\.venv\\Scripts\\handoff.exe` 或 `/path/to/.venv/bin/handoff`）。
- 也可以在终端手动运行 `handoff ls` 确认命令本身能正常执行。

## 4. 调用 `browser_*` 工具时提示缺少 `npx` 或启动超时

**原因**：Handoff 的 8 个核心管理工具零外部依赖，但直接操控网页的 `browser_*(account="...")` 路由需要调用本机 Node.js 的 `npx` 来拉起官方 `@playwright/mcp`。

**解决办法**：
1. 确认本机已安装 Node.js 18+，在终端运行 `node -v` 和 `npx -v` 能正常输出版本号。
2. 首次启动 `@playwright/mcp` 时可能需要从 npm 下载依赖包；如果网络较慢，可先在终端手动执行一次 `npx -y @playwright/mcp@latest --help` 完成缓存。

## 5. 本地端口说明（`18420` 与 `19222–19322`）

Handoff 使用两类**严格仅监听 `127.0.0.1`** 的本机端口：

- **`18420`**：桌面端与本地 Web UI 的默认服务端口。如果你已经在桌面运行了 Handoff 客户端，请勿在终端重复启动监听 `18420` 的实例；如需临时测试或排查，可显式指定其他端口，例如 `handoff ui --port 18429`。
- **`19222–19322`**：各账号独立窗口按需开启 CDP 调试时自动分配的本机端口段。运行 `handoff ls` 或 `handoff cdp <账号>` 可查看当前账号实际占用的端口。

如果提示端口被占用，检查是否已有 Handoff 托盘实例在后台运行（Windows 可在右下角系统托盘查看图标）。

## 6. 克隆本地 Edge / Chrome 后，打开独立窗口却需要重新登录

**原因**：克隆时主力 Edge 或 Chrome 仍在后台运行（包括托盘驻留进程），导致系统锁定了 `Cookies` 数据库，克隆过程中未能完整复制会话文件。

**解决办法**：
1. 在任务栏或系统托盘彻底退出主力 Edge / Chrome（等待 3～5 秒让后台进程退出干净）。
2. 重新执行克隆（桌面端或 `handoff import`），确认输出提示 `Cookies copied: yes`。
3. 克隆完成后即可重新打开你的主力浏览器。

## 7. Windows OAuth 选号路由没有弹出选号浮窗

**排查步骤**：
1. 运行 `handoff router --status`，确认 `Router registered (HKCU)` 为 `yes`。
2. 打开 Windows「设置 → 应用 → 默认应用」，确认 `HTTP` 和 `HTTPS` 的默认应用已切换为 **Handoff**。
3. 检查目标登录链接是否命中当前拦截规则；如需新增域名或路径关键字，运行 `handoff router --add <关键词>`。
4. 运行 `handoff router --test` 验证选号浮窗本身可以正常弹出。
