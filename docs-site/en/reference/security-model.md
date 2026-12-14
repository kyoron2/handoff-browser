# Security Model

Handoff Browser (`handoff-browser`) is engineered to make AI browser automation **safer** than attaching agents to your daily browser. This page documents our concrete security guarantees and recent hardening measures for technical review and auditing.

---

## 1. Zero Cookie or Browser-Password Decryption

- Handoff **never** decrypts, extracts, or injects browser `Cookies`, `Login Data`, or `Web Data` databases.
- Sessions work natively because Edge/Chrome runs directly against its own isolated `--user-data-dir` on your local machine.
- When using the optional local profile cloner (`handoff import`), sensitive browser credential and payment/autofill databases are **strictly excluded by default**:
  - `Login Data*`
  - `Web Data*`
  - `Account Web Data*`

## 2. Zero Main-Browser Overlap

- Every Handoff account lives in an isolated directory under `data/profiles/<account_id>/`.
- Your primary browser profile (personal banking, corporate SSO, password-manager extensions) is never attached to CDP or exposed to AI agents.

## 3. Zero CDP During Official Login (Chrome 136+ & DBSC Safe)

- `handoff login` (`start_official_login()`) strictly omits `--remote-debugging-port`.
- Remote debugging is enabled **only** on demand when you or your MCP client explicitly launches an account with `--cdp`.

## 4. Strict Loopback Binding & Local API Hardening

- **Loopback only (`127.0.0.1`)**: The desktop UI server (`127.0.0.1:18420`) and every per-account CDP port (`127.0.0.1:19222–19322`) bind strictly to `127.0.0.1` (`--remote-debugging-address=127.0.0.1`). Nothing listens on `0.0.0.0` or LAN interfaces.
- **Per-session API token authentication**: The local UI server generates a cryptographically random per-session token (`secrets.token_urlsafe(32)`), injects it into `index.html` via `<meta name="handoff-token" ... />` with `Cache-Control: no-store`, and verifies it on API requests so unauthorized local pages cannot drive your Handoff backend.
- **DNS-rebinding & CSRF protection**: Every request validates strict localhost `Host` and `Origin` headers, rejecting cross-origin or DNS-rebinding attempts.
- **Static path traversal protection**: Static assets are strictly resolved within `web/`, rejecting null bytes, backslashes, and parent-directory escapes.

## 5. Proxy Credential Redaction

- Proxy URLs containing embedded credentials (`http://user:pass@host:port`, `socks5://user:pass@host:port`, or scheme-less `user:pass@host:port`) are automatically scrubbed to `***@` before appearing in:
  - MCP tool responses (`list_accounts`, `open_account`) sent to LLM context windows.
  - CLI outputs (`handoff ls`, `handoff login`, `handoff up`).

## 6. OS-Native Vault Encryption & Portable Backups

Optional secrets you store in Handoff's vault (notes, backup codes, TOTP secrets, API keys) are encrypted at rest before hitting SQLite (`data/vault.db`):

| Platform | Encryption Mechanism |
| :--- | :--- |
| **Windows** | Native Windows DPAPI (`CryptProtectData` with domain-separated entropy) bound to your Windows user account |
| **macOS** | Master key stored in macOS Keychain + `AES-256-GCM` |
| **Linux** | User-only `0600` local master keyfile + `AES-256-GCM` |

- **Portable `.ghub` / `vault_sync.ghub` bundles**: Encrypted with `PBKDF2-HMAC-SHA256` key derivation + `AES-256-GCM` using your user-chosen passphrase.
- **Ephemeral 2FA over MCP**: The `get_totp` MCP tool returns **only** the live 6-digit code and remaining validity seconds—raw TOTP secrets and passwords are never exposed over MCP.

## 7. Playbooks Security Boundaries

- Playbooks (`data/playbooks/<site>/<slug>.md`) are plain Markdown guidance—Handoff **never** auto-executes JavaScript inside a playbook.
- Agent-created playbooks (`save_playbook`) are always saved as `status: "draft"` and **cannot** overwrite user-authored or verified playbooks.
- A built-in static scanner flags suspicious patterns (`document.cookie`, `fetch()`, `XMLHttpRequest`, `WebSocket`, `navigator.sendBeacon`, `eval()` / `new Function()`, hardcoded API tokens, and external domains inside JS fences) and attaches warnings whenever the playbook is read.

## Reporting a Vulnerability

If you discover a security issue in Handoff, please open a private security advisory on GitHub rather than posting exploit details in a public issue.
