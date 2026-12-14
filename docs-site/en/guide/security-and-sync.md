# Security & Cloud Sync

Handoff is designed to be **100% local-first**: there is no cloud account, no telemetry, and no remote server holding your sessions or credentials.

## OS-Native Local Protection

Any optional secrets you choose to store in Handoff—such as a 2FA (TOTP) secret, backup codes, or notes—are encrypted locally using your operating system's native protection before they ever touch disk:

- **Windows**: Protected with Windows native user-account encryption, so only your logged-in Windows user can read it.
- **macOS**: Protected with a master key stored in your macOS Keychain.
- **Linux**: Protected with a user-only local keyfile (`0600` permissions).

Handoff **never** reads or decrypts your browser's saved passwords or cookies.

---

## Live 6-Digit 2FA Codes (TOTP)

If you add a TOTP secret to an account card:

- The desktop app displays a live, auto-refreshing **6-digit 2FA code** with a countdown timer and 1-click copy.
- When you connect an AI agent via MCP, the `get_totp` tool returns **only** the temporary 6-digit code and remaining seconds—your raw 2FA secret and password are never sent to the AI model.

---

## Portable Encrypted Backups (`.ghub`)

Want to back up your account list, tags, notes, 2FA secrets, playbooks, and settings—or move them to a second computer?

1. Open **Settings → Backup & Sync** in the desktop app.
2. Choose **Export Encrypted Backup** and set a strong passphrase.
3. Handoff writes a portable `.ghub` file directly to your Downloads folder (and opens its location so you can store it safely).

To restore on another machine, click **Import `.ghub` Backup** and enter the same passphrase.

::: tip What is inside a `.ghub` backup?
A `.ghub` file backs up your Handoff vault metadata, encrypted secrets, settings, and playbooks. It does **not** include gigabytes of raw browser profile folders (`data/profiles/`), keeping backups small, fast, and clean.
:::

---

## Optional Cloud-Folder Sync

If you use OneDrive, Dropbox, iCloud Drive, or Syncthing across multiple devices, you can point Handoff's **Sync Folder** to a directory inside your cloud drive:

- Handoff writes an encrypted `vault_sync.ghub` bundle protected by your chosen sync passphrase.
- Your cloud provider only ever sees an encrypted file—never plaintext secrets.
- On your second machine, point Handoff to the same cloud folder and enter your passphrase to stay in sync.

For full cryptographic details and our security architecture, see [Security Model](/en/reference/security-model).
