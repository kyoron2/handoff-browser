# Windows OAuth 选号路由

在 Windows 上使用桌面开发工具或 CLI（例如 Claude Code、Codex、GitHub CLI、Google Cloud CLI、VS Code 插件等）登录授权时，它们通常会直接调用系统默认浏览器打开一个 OAuth 登录链接。

如果你同时管理多个工作号和个人号，系统默认浏览器往往直接进了错误的账号，每次都要手动复制链接再切窗口，非常麻烦。

**Handoff OAuth 选号路由**可以自动拦截匹配规则的授权链接，弹出一个轻量级的选号浮窗，让你点一下就用对应账号的独立窗口完成授权；而其他所有普通网页链接，都会毫秒级无感放行给你平时的日常浏览器（Edge 或 Chrome）。

::: info 平台与权限说明
- 仅支持 **Windows** 系统。
- 注册方式写入当前用户注册表（`HKCU`），**无需管理员权限**，也不会篡改系统级配置，随时可一键注销恢复。
:::

## 工作流程

1. 某个本地软件请求打开一个网址（例如 `https://accounts.google.com/o/oauth2/...`）。
2. Handoff 路由检查该网址是否命中你的**拦截规则**（不区分大小写的 URL 子串匹配）。
3. **命中规则**：立即弹出选号浮窗，你可以直接选择用哪个账号的独立窗口打开该授权链接，点击后自动拉起对应独立窗口完成 OAuth 回调。
4. **未命中规则**：直接交给你的日常放行浏览器（Edge 或 Chrome）打开，日常点击聊天软件里的普通链接完全不受影响。

## 快速启用（桌面端）

1. 打开 Handoff 桌面端，进入「**OAuth 链接路由**」页面。
2. 选择未命中规则时的**日常放行浏览器**（Edge 或 Chrome）。
3. 点击「**注册为系统可选浏览器**」，并在弹出的 Windows「默认应用」设置中，将 `http` / `https` 默认浏览器设为 **Handoff**。
4. 点击「**预览选号浮窗**」测试效果。

如果以后不再需要，在同一个页面点击「**取消注册**」并将默认浏览器改回 Edge / Chrome 即可彻底还原。

## 命令行管理（`handoff router`）

所有路由注册、规则增删与放行浏览器切换都支持通过命令行完成，也方便让 AI Agent 帮你维护规则：

```bash
# 查看当前注册状态、放行浏览器与全部拦截规则
handoff router --status
handoff router --status --json

# 注册为 Windows 可选浏览器（附带 --open-settings 会顺便打开系统默认应用设置页）
handoff router --register --open-settings

# 弹出测试用的选号浮窗
handoff router --test

# 添加一条或多条拦截规则（自动去重，不区分大小写）
handoff router --add github.com/login auth.openai.com

# 删除指定规则
handoff router --remove github.com/login

# 整体替换所有拦截规则
handoff router --set accounts.google.com github.com/login

# 恢复默认拦截规则
handoff router --reset-patterns

# 切换未命中规则时的日常放行浏览器（edge 或 chrome）
handoff router --fallback edge
handoff router --fallback chrome

# 取消注册（清理 HKCU 注册表项）
handoff router --unregister
```

## 规则编写建议

- 规则采用**不区分大小写的 URL 子串匹配**，建议填写尽量精准的授权路径片段（例如 `accounts.google.com/o/oauth2`、`github.com/login`、`auth.openai.com`），避免填写过宽泛的关键词导致普通阅读网页也被拦截。
- 如果你只想拦截本机开发工具发起的登录回调，可以保留默认的回调与授权域名规则，按需增删即可。
