---
layout: home

hero:
  name: Handoff
  text: You log in. Your AI agent drives.
  tagline: Isolated, persistent local browser windows for every account — ready to hand off safely to Claude Code, Cursor, Antigravity, and Codex.
  image:
    src: /favicon.svg
    alt: Handoff Logo
  actions:
    - theme: brand
      text: Quickstart
      link: /en/guide/quickstart
    - theme: alt
      text: Connect AI Agent / MCP
      link: /en/mcp/overview
    - theme: alt
      text: GitHub
      link: https://github.com/kyoron2/handoff-browser

features:
  - icon: 🪟
    title: One Account, One Isolated Window
    details: Every account runs in its own dedicated local browser directory, completely separated from your daily browser so personal cookies and passwords stay untouched.
  - icon: 🔑
    title: Pure Sign-In, Zero CDP Friction
    details: Sign in once with zero remote-debugging flags — passwords, Passkeys, and phone prompts work naturally without hitting Chrome 136+ default-profile blocks.
  - icon: 🤖
    title: One MCP Server for All Accounts
    details: Configure handoff mcp-server once in Claude Code, Cursor, Antigravity, or Codex and let your agent drive any account by name without cross-account leaks.
  - icon: 🛡️
    title: 100% Local & Transparent Security
    details: Never extracts or decrypts browser cookies. All local debugging ports bind strictly to 127.0.0.1, and 2FA lookup returns only the live 6-digit code.
  - icon: 🌐
    title: Per-Account Proxies & Encrypted Sync
    details: Assign HTTP / SOCKS5 proxies or direct connections per account, with OS-native local storage and passphrase-protected backup files for moving across machines.
  - icon: 📚
    title: Reusable Web Playbooks
    details: Turn repeatable web workflows into saved playbooks so future agent runs skip redundant exploration and stay reliable.
---

<div class="handoff-workflow">

## Three Steps from Login to Handoff

No fragile browser flags, and no need to expose your daily browser to an AI agent:

<div class="handoff-steps">
  <div class="handoff-step">
    <span class="handoff-step-badge">Step 1 · You Log In</span>
    <h3>Open a Pure Isolated Window</h3>
    <p>Run <code>handoff login work</code> or add an account in the desktop app. Zero debugging flags are passed during sign-in so passwords, Passkeys, and 2FA work normally.</p>
  </div>
  <div class="handoff-step">
    <span class="handoff-step-badge">Step 2 · Persistent Local State</span>
    <h3>Keep Sessions Separate</h3>
    <p>Each account keeps its own local browser directory, isolated from your main browser and from other accounts. Close it anytime — your session stays signed in.</p>
  </div>
  <div class="handoff-step">
    <span class="handoff-step-badge">Step 3 · Agent Drives</span>
    <h3>Hand Off via Unified MCP</h3>
    <p>Configure <code>handoff mcp-server</code> once. Ask your agent to work with the <code>work</code> account, and Handoff lazily launches that isolated window over <code>127.0.0.1</code>.</p>
  </div>
</div>

### Next Steps

- Ready to launch your first isolated window in 3 minutes? Start with the [Quickstart](/en/guide/quickstart).
- Connecting Claude Code, Cursor, Antigravity, or Codex? See the [Unified MCP Server guide](/en/mcp/overview).
- Want to verify how local isolation and credentials work? Read the [Security Model](/en/reference/security-model).

</div>
