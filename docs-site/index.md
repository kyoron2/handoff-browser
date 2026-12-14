---
layout: home

hero:
  name: Handoff
  text: 你负责登录，AI 负责干活
  tagline: 为每个账号提供独立、持久化的本地浏览器独立窗口，安全交接给 Claude Code、Cursor、Antigravity 与 Codex。
  image:
    src: /favicon.svg
    alt: Handoff Logo
  actions:
    - theme: brand
      text: 快速上手
      link: /guide/quickstart
    - theme: alt
      text: 接入 AI Agent / MCP
      link: /mcp/overview
    - theme: alt
      text: GitHub 仓库
      link: https://github.com/kyoron2/handoff-browser

features:
  - icon: 🪟
    title: 一账号一独立窗口
    details: 每个账号运行在独立的本地浏览器目录中，与你的日常主力浏览器彻底隔开，互不串号，绝不暴露主力浏览器的个人 Cookie 与密码。
  - icon: 🔑
    title: 纯净登录，绕开风控
    details: 登录阶段完全不挂远程调试参数，原生支持密码、Passkey 与手机确认，避免 Chrome 136+ 默认目录限制和自动化登录拦截。
  - icon: 🤖
    title: 统一 MCP，配一次控全号
    details: 在 Claude Code、Cursor、Antigravity 或 Codex 中配置一次 handoff mcp-server，AI 即可按账号名直接拉起对应独立窗口干活。
  - icon: 🛡️
    title: 100% 本地与透明安全
    details: 绝不提取或解密浏览器 Cookie，所有本地调试端口严格仅限本机 127.0.0.1，MCP 获取 2FA 仅返回临时 6 位动态码。
  - icon: 🌐
    title: 通用代理与多端同步
    details: 支持为每个账号单独配置 HTTP / SOCKS5 代理或直连，内置系统级本地加密与带口令的加密备份文件，方便跨设备迁移。
  - icon: 📚
    title: Playbooks 工作流沉淀
    details: AI 跑通一次固定网页流程后可沉淀为可复用剧本，下次执行直接按步骤直达目标，减少重复探索。
---

<div class="handoff-workflow">

## 三步完成人机交棒

不用折腾复杂的浏览器参数，也无需把主力浏览器直接交给 AI：

<div class="handoff-steps">
  <div class="handoff-step">
    <span class="handoff-step-badge">第 1 步 · 你来登录</span>
    <h3>打开纯净独立窗口</h3>
    <p>运行 <code>handoff login work</code> 或在桌面端新建账号。登录时零调试参数，用熟悉的密码、Passkey 或手机验证完成官方登录。</p>
  </div>
  <div class="handoff-step">
    <span class="handoff-step-badge">第 2 步 · 本地隔离留存</span>
    <h3>登录态持久保存</h3>
    <p>登录状态保存在该账号专属的本地目录中，与主力浏览器及其他账号互不干扰，关掉窗口后下次打开依然保持登录。</p>
  </div>
  <div class="handoff-step">
    <span class="handoff-step-badge">第 3 步 · AI 按需接管</span>
    <h3>统一 MCP 一键驱动</h3>
    <p>配置一次 <code>handoff mcp-server</code>，只需告诉 AI「用 work 账号打开页面」，Handoff 会自动在 <code>127.0.0.1</code> 启动对应独立窗口并交棒。</p>
  </div>
</div>

### 准备好了吗？

- 想在 3 分钟内跑通第一个独立窗口？直接查看 [快速上手](/guide/quickstart)。
- 已经装好 Handoff，想接入 Claude Code / Cursor / Antigravity / Codex？前往 [统一 MCP 服务端接入](/mcp/overview)。
- 关心数据存在哪、安全边界在哪里？阅读 [安全模型](/reference/security-model)。

</div>
