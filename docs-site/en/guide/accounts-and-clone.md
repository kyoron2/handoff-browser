# Accounts & Local Cloning

Handoff gives you two ways to populate an isolated window: **Pure Official Sign-In** (recommended) or **Non-Destructive Local Cloning** from an existing Edge or Chrome profile.

---

## Method 1: Pure Official Sign-In (Recommended)

Best for keeping each account clean, lightweight, and free of leftover extensions or browsing history.

### Via CLI

```bash
handoff login work
```

Optional flags:

```bash
handoff login work --browser chrome --tier hot --proxy http://127.0.0.1:7890
```

- Handoff opens a clean, separate browser window with **zero CDP flags**.
- Sign in to Google, GitHub, X, Notion, or any website normally.
- Handoff automatically detects Google sign-ins and saves the profile. For non-Google sites, simply press `Enter` in the terminal (or click **Save** in the desktop app) once you are logged in.

### Via Desktop App

1. Click **Add Account** in the top bar.
2. Choose **Official Sign-In**, pick Edge or Chrome, and optionally set a label or proxy.
3. Complete sign-in in the opened window and click **Save**.

---

## Method 2: Non-Destructive Local Profile Cloning

Already signed into a work or personal profile in your local Microsoft Edge or Google Chrome? You can clone it into an isolated Handoff window without modifying or disrupting your original browser.

### What Gets Copied—and What Is Skipped

Handoff copies only the session data needed to keep you logged in, while **strictly excluding sensitive credential databases and bulky caches**:

- **Skipped by default (security)**:
  - `Login Data*` (saved browser passwords)
  - `Web Data*` (autofill & payment cards)
  - `Account Web Data*` (synced account autofill & payment data)
- **Skipped by default (disk space & locks)**:
  - Browser caches (`Cache`, `Code Cache`, `GPUCache`, `ShaderCache`, `CacheStorage`, `blob_storage`, etc.)
  - Lock files (`Singleton*`, `lockfile`, `parent.lock`)

::: warning Close your main browser briefly before cloning
On Windows, Edge and Chrome lock their `Cookies` database while running. Close your main browser for a few seconds before cloning so Handoff can copy a clean, intact session. Your original profile is never modified.
:::

### Scan and Clone via CLI

```bash
# 1. Scan local Edge and Chrome profiles
handoff import --scan

# 2. Clone a specific profile into an isolated Handoff window
handoff import --browser edge --profile "Profile 1" --label work --tier hot
```

You can also do this visually in the desktop app under **Add Account → Clone Local Profile**.

---

## Organizing Your Accounts

In the desktop app (click any account card to edit in the centered modal), you can customize:

- **Display Label & Tags**: Give each account a short, memorable alias (like `work`, `personal`, or `creator-us`) that you can pass directly to CLI commands and MCP tools.
- **Pinning & Tiers (`hot` / `cold`)**: Pin frequent accounts to the top and organize them by usage tier.
- **Default App URL**: Set a landing page for App mode (`handoff up <account> --app`).
- **Per-Account Proxy**: Assign a dedicated HTTP/SOCKS5 proxy or `direct` connection (see [Proxy Configuration](/en/guide/proxy)).
- **Quick Credentials & 2FA**: Optionally store notes, backup codes, or a TOTP secret for live 6-digit 2FA codes (see [Security & Cloud Sync](/en/guide/security-and-sync)).
