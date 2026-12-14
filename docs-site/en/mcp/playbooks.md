# Playbooks (Reusable Web Workflows)

When an AI agent automates a complex website for the first time, it often spends dozens of turns taking page snapshots and figuring out where buttons live. **Playbooks** let you save those proven steps once—as plain Markdown files—so future sessions and other AI agents can execute the same workflow in seconds.

## Where Playbooks Live

Playbooks are stored in `data/playbooks/<site>/<slug>.md` (with YAML front matter + Markdown body), strictly outside `data/profiles/` so browser cache cleanup never deletes them. They are also included when you export an encrypted `.ghub` backup.

Each playbook has a **scope**:
- **`account` (default)**: Bound strictly to a specific account (physically isolated so two accounts can even have playbooks with the same name without overwriting each other).
- **`all`**: Shared across all accounts that visit the same site domain.

---

## Recommended Agent Workflow

1. **Check before exploring**: When opening a familiar site, call `get_playbooks(account="work")` (without `name`) to fetch a lightweight list of available playbooks.
2. **Load full instructions**: If a matching playbook exists, call `get_playbooks(account="work", name="<playbook-name>")` to read the step-by-step instructions.
3. **Save new discoveries**: After figuring out a repeatable workflow, call `save_playbook(...)` with:
   - Target URLs
   - Stable role/text selectors (avoid ephemeral snapshot refs like `e12`)
   - Optional read-only JavaScript extraction snippets

---

## Draft Review & Security Guardrails

Playbooks are designed with strict safety boundaries so AI-generated notes can never silently turn into unauthorized scripts:

1. **Read-only guidance, never auto-executed**  
   Handoff **never** executes JavaScript inside a playbook automatically. Playbooks are plain Markdown handed to your AI agent, which still follows its normal tool-confirmation flow before running `browser_evaluate`.
2. **AI-saved playbooks are always `draft`**  
   Any playbook created via `save_playbook` is marked `status: "draft"` and `source: "agent"`. An AI agent **cannot** overwrite a user-authored or already-verified playbook—if it tries to save under the same name, Handoff forks it as a separate draft for your review.
3. **Built-in static risk scanner**  
   Every playbook is scanned for suspicious patterns—such as `document.cookie`, `fetch()`, `XMLHttpRequest`, `WebSocket`, `navigator.sendBeacon`, `eval()` / `new Function()`, hardcoded API tokens, or external domains inside JS code blocks. Any findings are surfaced as `warnings` and a `security_notice` whenever the playbook is read.
4. **Human verification in the desktop app**  
   You can inspect, edit, verify, or delete playbooks in the Handoff desktop app. Once you review a draft and mark it **Verified**, agents know it is trusted.
