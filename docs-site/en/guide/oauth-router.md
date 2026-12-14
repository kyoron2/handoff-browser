# Windows OAuth Link Router

When a desktop app or CLI tool (such as Claude Code, VS Code, Cursor, or `gcloud`) opens your browser for an OAuth sign-in, Windows normally sends the link straight to your default browser—often logged into the wrong account.

Handoff's **OAuth Link Router** (`handoff router`) registers Handoff as a lightweight Windows browser option (under `HKCU`, no admin rights required) so login links pop up a fast **1-click account picker**, while everyday links pass straight through to your normal browser.

---

## How It Works

1. Any `http://` or `https://` link opened from another app hits Handoff's lightweight router first.
2. Handoff checks the URL against your **intercept patterns** (case-insensitive substring matches, such as `accounts.google.com`, `github.com/login`, or `127.0.0.1` OAuth callbacks).
   - **If it matches**: A compact floating account picker appears so you can click which isolated window should handle the login.
   - **If it does not match**: The URL passes straight through to your everyday fallback browser (Edge or Chrome) with zero interruption.

---

## Setup in 2 Steps

### 1. Register Handoff as a Windows Browser Option

Run:

```bash
handoff router --register --open-settings
```

Or click **Register Link Router** in the Handoff desktop app under **Settings → Link Router**.

### 2. Set Handoff as Default for HTTP / HTTPS

In the Windows **Default Apps** window that opens, select **Handoff** and assign it as the default handler for `HTTP` and `HTTPS`.

Want to preview the picker popup without triggering a real OAuth flow?

```bash
handoff router --test
```

---

## Managing Rules & Fallback Browser

You can view and edit intercept patterns from either the desktop app or the CLI:

```bash
# Check registration status, fallback browser, and active patterns
handoff router --status
handoff router --status --json

# Add one or more URL patterns (case-insensitive substring, auto-deduplicated)
handoff router --add github.com/login auth.openai.com

# Remove patterns
handoff router --remove github.com/login

# Replace the entire pattern list
handoff router --set accounts.google.com github.com/login

# Reset patterns back to Handoff defaults
handoff router --reset-patterns

# Change the everyday fallback browser for non-matching links
handoff router --fallback edge    # or chrome
```

---

## Unregistering

To cleanly remove Handoff from Windows browser options at any time:

```bash
handoff router --unregister
```

Then switch your Windows `HTTP`/`HTTPS` default back to Edge or Chrome in Windows Default Apps.
