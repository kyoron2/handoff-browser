# Changelog

All notable changes to **handoff-browser** are documented in this file.

## v2.19
- **Command Palette Workspace Sets**: `Ctrl/Cmd + K` quick palette now searches saved Workspace Sets and launches an entire group of isolated windows (`POST /api/workspace-sets/{id}/launch`) with a single Enter key.
- **Release Documentation**: Added full v2.0–v2.19 `CHANGELOG.md` and refreshed the README AI Cockpit preview screenshot (`docs/screenshots/hf_v218_02_cockpit_dark_v218.png`).

## v2.18
- **One-Click CDP Copy**: Clicking the live `CDP :<port>` badge on any running isolated window card or list row copies `http://127.0.0.1:<port>` directly to the clipboard for Playwright / Browser-Use integration.
- **Cockpit MCP Quick Copy**: Added a compact footer bar inside the AI Cockpit drawer to copy the standard `handoff mcp-server` JSON configuration in one click.

## v2.17
- **Interactive Top Status Bar**: Clicking the "Isolated Windows" metric in the 48px top status bar toggles the `Running` filter directly (persisted in `localStorage`).
- **Copy Audit Summary**: Added a one-click "Copy Summary" action in the AI Cockpit to copy a sanitized plain-text digest of the latest 10 filtered audit events.

## v2.16
- **All-Field Smart Search & Match Counter**: Account search now matches labels, emails, tags, notes, quick URLs (`quick_urls`), and allowed domains (`ai_allowed_domains`), with a live `Showing X / Y isolated windows` indicator.
- **Audit Time-Window Filter (`since_hours`)**: Extended `VaultStore.list_audit_events()`, `GET /api/audit-feed`, and `GET /api/audit-feed/export` with optional `since_hours` filtering and added `Last 1h / Last 24h / All` pills in the AI Cockpit.

## v2.15
- **Read-Only Web Doctor Diagnostics**: Extracted shared `collect_doctor_report()` and added `GET /api/doctor` plus a Settings "Environment Doctor" card showing detected browsers (Edge / Chrome / Brave), Playwright MCP readiness, local inventory stats, and one-click sanitized diagnostic summary copy.

## v2.14
- **`handoff doctor` CLI**: Added read-only `handoff doctor [--json]` environment diagnostics subcommand without mutating running ports or leaking credentials.
- **README v2 Screenshots**: Embedded real-machine light/dark v2 screenshots under `docs/screenshots/`.

## v2.13
- **Global Tag Governance**: Added `POST /api/tags/rename` (with automatic case-insensitive merge & deduplication) and `POST /api/tags/delete` (strictly preserving encrypted secrets), plus a unified Tag Manager drawer.
- **Keyboard Quick Launch (`Alt+1..9`)**: Bound `Alt+1` through `Alt+9` to launch or focus the corresponding isolated window card directly.

## v2.12
- **Batch Idle Cache Cleanup**: Added `POST /api/accounts/clear-cache/batch` and `HandoffClient.clear_idle_caches()`, safely skipping running windows and reclaiming disk space across all stopped isolated windows.

## v2.11
- **Safe Per-Window Cache Cleanup**: Added `POST /api/accounts/{id}/clear-cache` that blocks running windows (`409 Conflict`) and deletes only whitelisted browser cache subdirectories while preserving login sessions, cookies, and extensions.

## v2.10
- **Workspace Sets**: Added full CRUD (`GET/POST/DELETE /api/workspace-sets`) and one-click batch launch/stop (`POST /api/workspace-sets/{id}/{launch,stop}`) to open or close grouped isolated windows together.
- **Idempotent Inventory Template Import**: Added `POST /api/accounts/import-inventory` for sharing sanitized team workspace templates without overwriting existing credentials.

## v2.9
- **Visual Alignment & 8-Color Tag Badges**: Refined dark/light card alignment, 8-color deterministic tag badges, and compact list ergonomics.

## v2.8
- **Global AI Emergency Pause / Resume**: Added `POST /api/ai-guard/pause-all` & `POST /api/ai-guard/resume-all` (and Python SDK `HandoffClient.pause_all_ai()` / `resume_all_ai()`) to immediately halt or restore all MCP tool calls across every isolated window.
- **Sanitized Inventory Export**: Added `GET /api/accounts/export-inventory` (Markdown / JSON) with zero passwords, TOTP secrets, or proxy credentials.

## v2.6 – v2.7
- **Reusable Proxy Profiles**: Added global HTTP / SOCKS5 proxy profile pool (`GET/POST/DELETE /api/proxy-profiles`, TCP speed test, and per-window binding) with automatic credential redaction (FlClash / Mihomo rule generation kept as an optional advanced preset).
- **Recent Launches**: Added `GET /api/accounts/recent` and `POST /api/accounts/launch-recent` to reopen recently used isolated windows in one click.

## v2.5
- **Per-Window Proxy TCP Speed Test**: Added `POST /api/accounts/{id}/test-proxy` and `HandoffClient.test_proxy()` to measure direct/proxy TCP reachability and latency while redacting proxy credentials.

## v2.4
- **Batch Operations & Health Sweep**: Added `POST /api/accounts/batch` (batch tags/pin without touching secrets) and `POST /api/accounts/health/batch` (parallel zero-cookie login health check).
- **Multi-Field Audit Filtering & Safe Export**: Extended `GET /api/audit-feed` and added `GET /api/audit-feed/export` (CSV/JSON) with formula-injection neutralization and proxy-secret redaction.

## v2.0 – v2.3
- **AI Cockpit & Live Audit Feed**: Real-time MCP operation stream (`GET/DELETE /api/audit-feed`), per-window AI guardrails (`ai_readonly`, `ai_paused`, `ai_allowed_domains`, and three-tier safety presets).
- **Cross-Process AI Leases**: Compare-and-swap lease locking across concurrent AI Agents with TTL auto-expiry and Web UI force-release.
- **Zero-Cookie Login Health Radar**: Inspects active window URLs/titles via CDP to detect `healthy` vs. `needs_login` without ever reading browser cookies or credential databases.
- **Site Playbooks, Quick URLs & Python SDK**: Added reusable per-site automation playbooks with risk scanning, quick launch URLs, workflow bundles (`/api/bundles`), and the `HandoffClient` Python SDK.
