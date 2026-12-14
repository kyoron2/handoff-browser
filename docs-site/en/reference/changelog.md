# Changelog

Key milestones and recent improvements in Handoff Browser (`handoff-browser`).

---

## v1.0.0 — Security Hardening, Playbooks & Unified Multi-Account MCP

### Security & Stability Hardening
- **Per-session local API token authentication**: Added per-session token injection and verification on the local UI server, alongside strict `Host`/`Origin` validation against DNS-rebinding and CSRF.
- **Proxy credential redaction**: Automatically masks `user:pass@` as `***@` in all MCP responses and CLI outputs so proxy passwords never enter LLM context or terminal logs.
- **Expanded local-clone exclusions**: Local Edge/Chrome cloning now skips `Account Web Data*` in addition to `Login Data*` and `Web Data*`.
- **Large MCP response stability**: Fixed async pipe handling so large Playwright snapshots and screenshots never stall the MCP server.

### Unified MCP Server & Playbooks
- **Stateless multi-account Playwright MCP routing**: Added built-in `@playwright/mcp` proxy routing so every `browser_*` tool accepts an explicit `account` parameter with lazy window startup and zero cross-account state pollution.
- **Per-account & per-site Playbooks**: Added `get_playbooks` and `save_playbook` MCP tools, physical per-account isolation, `draft` vs. `verified` review workflow, static risk scanning, and `.ghub` backup inclusion.
- **One-line Agent Skill**: Shipped `skills/handoff/SKILL.md` installable via `npx skills add kyoron2/handoff-browser`.

### Desktop Experience & Performance
- **Bilingual UI (English / Chinese)**: Added live language switching in Settings with full English and Chinese UI translations.
- **Centered modal account editor & quick credentials**: Redesigned account editing into a clean centered modal with quick-copy credentials and streamlined card menus.
- **Memory optimization**: Added configurable hot-window limits, background tab sleeping, tray UI memory release, and faster memory reclamation for AI-launched windows.
- **Windows OAuth Link Router CLI**: Added `handoff router --add / --remove / --set / --reset-patterns / --fallback` to manage URL intercept rules directly from the terminal.
- **Direct `.ghub` backup export**: Desktop backup export now saves directly to the Downloads folder and highlights the file in Explorer.
