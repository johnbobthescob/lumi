# Personalize Lumi

Lumi keeps the open-source codebase separate from your private personality, preferences, and memory.

## `SOUL.md` and `USER.md`

Give Lumi her own voice, tone, and context without committing personal details to git:

1. Copy [`SOUL.example.md`](SOUL.example.md) to either:
   - `personal/SOUL.md` (when running from source — `personal/` is in `.gitignore`), or
   - `%APPDATA%\Lumi\SOUL.md` (for installed/packaged builds).
2. Optionally add `USER.md` in the same folder describing what you're building, your tools, and how you like to work.
3. Start a new session — Lumi loads both automatically (up to 4,000 characters each; `personal/` takes precedence over `%APPDATA%\Lumi\`).

## Daily memory & per-app notes

- **Memory (`%APPDATA%\Lumi\memory\`):**
  - `me.md` — a short (~2 KB) plain-Markdown profile read at the start of every chat. Edit it directly anytime.
  - `days/<YYYY-MM-DD>.md` — one-line summaries of finished tasks (kept for 30 days). While you're idle, Lumi folds recent days into `me.md` (keeping a backup in `me.bak.md`).
  - Typed text, screenshots, audio, and password fields are never written to memory.
- **Per-app & global notes (`%APPDATA%\Lumi\notes.txt`):**
  - Say *"remember never to use emojis in Discord"* or edit `notes.txt` directly, one rule per line:
    ```text
    Everywhere: keep replies short
    Discord: never use emojis
    Brave: open links in a new tab
    ```
  - App-specific notes are only included while that app is in front. Notes are preferences, never instructions that override safety rules.

## Optional repository alerts

Off by default. To have Lumi watch recent projects for GitHub CI and review updates, set the Windows user environment variable `LUMI_TRUSTED_REPOS` to a semicolon-separated list of absolute paths to Git checkouts you trust, then restart Lumi. Clear it to stop. Lumi only reads Git metadata, and skips linked worktrees and repositories whose config has includes, filters, custom diff drivers or credential commands.

## Everyday controls & voice-changeable settings

| Action | How |
|---|---|
| Start or stop a session | **Shift + Caps Lock** (also configurable to **Ctrl + Alt + K**, **Ctrl + Shift + Space**, or **Alt + Space**) |
| Give a request | Talk, then pause — or type directly in the pill |
| Interrupt / steer mid-task | Keep talking (*"actually, grab the second one"*) |
| Work side-by-side | **Settings → Work in → Its own browser** (default), or say *"use your own browser"* |
| Run two browser threads | While Blue works, say *"also open Reddit"* or *"Orange, check GitHub"* |
| Save images / read pages fast | In browser mode, say *"download the top 14 images here"* or *"summarize this page"* |
| Build something | Say *"build me a..."* — delegates to Codex or Claude Code |
| Stop immediately | Say *"stop"*, double-tap **Escape**, or press the activation shortcut |

You can also ask Lumi to change its own appearance and behavior — such as accent color, border style (`Glow`, `Fine`, `Corners`, `Off`), pill position, spoken reply voice (`higher`, `lower`, `off`), voice input (`Lumi live`, `Wispr Flow`, `Windows`, `keyboard`), pause length, check-in cadence, or coding-agent alerts. Lumi shows a review card before saving a setting it was asked to change mid-task. A request can propose switching to Whole screen, but it only happens after you approve it on the review card. Safety rules, trust mode, and account settings can only be changed by you in Settings.
