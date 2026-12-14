# 更新日志

本页汇总 Handoff Browser 近期的重要功能演进与安全稳定修复。完整提交记录可前往 [GitHub 仓库提交历史](https://github.com/kyoron2/handoff-browser/commits/main) 查看。

## 近期重点更新

### 安全加固与稳定性提升
- **本地 API 会话 Token 鉴权**：本地桌面端服务新增每会话随机 `X-Handoff-Token` 校验，并强化 `Host` / `Origin` 与 `Content-Type` 校验，防御跨站与 DNS 重绑定攻击。
- **代理凭据全局脱敏**：CLI 与 MCP 返回中的所有带用户名密码的代理 URL 均自动脱敏为 `***@`，避免代理凭据进入大模型上下文或终端日志。
- **克隆隐私隔离升级**：本地 Edge / Chrome 非破坏性克隆新增默认跳过 `Account Web Data*`，进一步确保浏览器保存的自动填充与账户凭据不被复制进独立窗口。
- **MCP 通信稳定性修复**：修复 Playwright MCP 代理在大体积网页快照响应下的读取挂死问题。

### 桌面端交互与体验升级
- **居中圆角编辑弹窗**：账号编辑与密钥管理升级为居中圆角单页弹窗，精简卡片菜单，新增快捷凭证复制与快速设置入口。
- **多语言实时切换**：支持中英文界面实时切换，并在常规设置中统一管理。
- **托盘与内存优化**：修复托盘恢复白屏问题；支持托盘常驻时释放界面内存、开启标签页休眠、设置热窗口上限自动回收以及 AI 窗口加速释放。
- **备份导出体验优化**：桌面端导出 `.ghub` 备份改为直接保存至下载目录并自动定位文件，同时将 Playbooks 操作剧本纳入备份范围。

### AI Agent 生态与工作流能力
- **Playbooks 操作剧本**：新增账号级与同站点共享的网页工作流剧本存储（`data/playbooks/`）、MCP 读写工具（`get_playbooks` / `save_playbook`）、草稿审核机制与静态安全风险扫描，并按账号物理隔离专属剧本避免同名覆盖。
- **无状态多账号 Playwright 路由**：统一 MCP 服务端（`handoff mcp-server`）原生透传 `@playwright/mcp` 全部 `browser_*` 工具并自动注入 `account` 参数，实现一次配置驱动全部账号且零串号。
- **CLI OAuth 路由规则管理**：`handoff router` 新增 `--add`、`--remove`、`--set`、`--reset-patterns` 与 `--fallback` 参数，支持命令行与 AI Agent 直接维护 Windows 选号路由规则。

### 打包与分发
- **Windows 独立打包完善**：完善 `Handoff.exe` 打包路径解析、隐藏导入与内置 `skills/handoff/` 资源打包，支持无 Python 环境开箱即用。
