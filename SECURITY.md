# Security Policy & Architecture Promise

Handoff (`handoff-browser`) is built to make AI browser automation **safer** than attaching agents to your primary browser.

## Core Security Guarantees

1. **Zero Cookie or Browser-Password Decryption**
   - Handoff **never** decrypts, extracts, or transmits browser `Cookies`, `Login Data`, or `Web Data` databases.
   - When using the optional local profile cloner, browser password and autofill/payment databases (`Login Data*`, `Web Data`) are **excluded by default**.
   - Sessions work natively because Edge/Chrome runs directly against its own isolated `--user-data-dir` on your local machine.

2. **Zero Main-Browser Exposure**
   - Every Handoff account lives in an isolated directory under `data/profiles/<account_id>/`.
   - Your daily browser profile (banking, personal email, password manager extensions) is never attached to CDP or exposed to AI agents.

3. **Zero CDP During Official Login (Chrome 136+ & DBSC Safe)**
   - `handoff login` (`start_official_login()`) strictly omits `--remote-debugging-port`.
   - Remote debugging is enabled **only** on demand when you or your MCP client explicitly launches a profile with `--cdp`.

4. **Strict Loopback Binding (`127.0.0.1` Only)**
   - The local desktop UI backend (`127.0.0.1:18420`) and every per-account CDP port (`127.0.0.1:19222–19322`) bind strictly to `127.0.0.1` (`--remote-debugging-address=127.0.0.1`).
   - Nothing listens on `0.0.0.0` or LAN interfaces, and no telemetry or cloud backend exists.

5. **OS-Native Credential Encryption**
   - Optional secrets you explicitly store in Handoff's vault (passwords, TOTP secrets, backup codes, API keys) are encrypted at rest using:
     - **Windows**: Native DPAPI (`CryptProtectData`) bound to your Windows user account.
     - **macOS**: macOS Keychain master key + AES-256-GCM.
     - **Linux**: `0600` user-only master keyfile + AES-256-GCM.
   - The MCP `get_totp` tool returns **only** the ephemeral 6-digit TOTP code and remaining seconds — raw TOTP secrets and passwords are never exposed over MCP.
   - Portable `.ghub` / `vault_sync.ghub` sync bundles are encrypted with PBKDF2-HMAC-SHA256 + AES-256-GCM using your user-chosen passphrase.

## Reporting a Vulnerability

If you discover a security issue in Handoff, please open a private security advisory on GitHub rather than posting exploit details in a public issue.
