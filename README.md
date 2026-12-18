<p align="center">
  <img src="docs/banner.jpg" alt="Lumi: voice-first AI partner for Windows" width="100%">
</p>

<p align="center">
  <img alt="Windows 11" src="https://img.shields.io/badge/Windows-11-0b1018?logo=windows11&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-0b1018?logo=python&logoColor=white">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-0b1018"></a>
</p>

<h1 align="center">Lumi</h1>

<p align="center"><b>Your voice-first AI partner on Windows — weaving your browser, desktop, and coding agents together like threads on a loom.</b></p>

## Install

**Requirements** — Windows 10/11 x64 and a signed-in [Codex CLI](https://github.com/openai/codex) or [Claude Code](https://code.claude.com/docs/en/quickstart). Browser mode also needs Brave, Chrome, or Edge.

Run this in PowerShell to install Lumi for your account. The [script](install.ps1) checks the ZIP against the release's SHA-256 checksum. No administrator access is required.

```powershell
irm https://raw.githubusercontent.com/johnbobthescob/lumi/main/install.ps1 | iex
```

Or download [LumiSetup.exe](https://github.com/johnbobthescob/lumi/releases/latest/download/LumiSetup.exe). Lumi isn't code-signed yet. If SmartScreen says **Windows protected your PC**, verify the download came from this repository before choosing **More info** → **Run anyway**.

**Uninstall** through Windows Settings → Apps → Lumi. For a PowerShell install, you can also run the command below. Both methods keep your data. Append `-RemoveData` to the command to erase Lumi's roaming and local data too.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/johnbobthescob/lumi/main/install.ps1))) -Uninstall
```

> **Why "Lumi"?** From *loom* — weaving multiple threads into finished fabric. Lumi sits on top of the tools and AI subscriptions you already have (Codex, Claude Code, and your own browser), turning voice commands into parallel browser threads, rapid research, and finished builds while you keep working.

Press **Shift + Caps Lock**, say what you want (*"build me a snake game"*, *"grab the top 14 saved images from this page"*, *"check what my coding agents are doing"*), and Lumi routes it to the smartest tool for the job — without hijacking your mouse or making you manage extra API keys.

<p align="center">
  <img src="docs/pill.png" alt="Lumi's floating pill: listening, working, and replying" width="420">
</p>

> Lumi (formerly Windfall) is an independent open-source project under MIT. It is not affiliated with or endorsed by OpenAI, Anthropic, or Wispr. Portions build on ideas and code from [Freefall](https://github.com/walidboulanouar/freefall) (MIT).

---

## What Lumi Does

- **Voice-first, on-device by default.** Built-in streaming speech recognition ([sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) + NVIDIA Parakeet TDT 110M) runs locally in ~0.1–0.2 s with zero third-party app required — audio never leaves your PC. Type in the pill whenever you can't speak, or optionally switch to Wispr Flow, Windows Speech, or Codex direct audio.
- **Speaks back.** Fast on-device voice replies (Supertonic) that cut off automatically the moment you interrupt or give a new command.
- **Works alongside you in parallel browser threads (Blue & Orange).** In **Its own browser** mode (the default), Lumi drives isolated Brave, Chrome, or Edge windows with its own cursor. If you select **Settings → Work in → Whole screen**, Lumi controls your real mouse and keyboard.
- **Fast browser `extract` & batch `download` (no blind pixel-clicking).** Instead of burning dozens of screenshots clicking images or scrolling feeds one by one, Lumi can read page text, links, and image URLs straight from its browser tab and batch-download up to 25 public files into `Downloads\Lumi\` in seconds.
- **Hands coding jobs to real coding agents.** Say *"build me a..."* and Lumi delegates to Codex or Claude Code in `%USERPROFILE%\Lumi Projects\<project>`, watches progress on its live coding-agent board, and previews completed web builds in its isolated browser. Whole screen mode only announces completion.
- **Optional repository alerts.** Monitoring is off by default. To check recent projects for GitHub CI and review updates, set the Windows user environment variable `LUMI_TRUSTED_REPOS` to a semicolon-separated list of absolute paths to trusted Git checkouts and restart Lumi. Clear it to stop monitoring. Lumi skips linked worktrees and repositories with includes, filters, custom diff drivers or credential commands.
- **Live coding-agent board & MCP server.** Connect Claude Code and Codex hooks so Lumi announces when a session finishes or needs your input, and expose Lumi as an MCP server (`start.py --mcp`) so your coding agents can hand browser work back to Lumi.
- **Bring Your Own Soul (`SOUL.md` + `USER.md`).** Keep the open-source engine clean while giving *your* Lumi her own voice, personality, anti-patterns, and goals in a private, gitignored `personal/` folder (or `%APPDATA%\Lumi\`). Start from [`docs/SOUL.example.md`](docs/SOUL.example.md).
- **Token-efficient by design.** Compact 1088px screenshots, aggressive thread refresh (`REFRESH_TURNS = 8`) so old screenshots don't snowball your quota, zero-screenshot fast path for casual chat, instant local commands (*"scroll down"*, *"next tab"*, *"open Spotify"*) with zero model call, and smart effort scaling when recovering from tough steps.
- **Trust modes (`Standard` vs `Full`).** Safe open-source defaults out of the box (`Standard`), plus a user-controlled **Full Trust** switch in Settings for power users who want zero soft-countdown friction on their own machine.
- **Rust-accelerated hooks & screen capture.** Optional native Rust DLLs (`native/hooks` and `native/fast`) keep global keyboard/mouse hooks lag-free and screenshots snappy, with clean Python fallbacks.
- **Plan-limit meter, task queue & Test & repair.** Tracks your ChatGPT/Claude usage logs, queues tasks for later, and includes a built-in self-diagnostic tool (*"check yourself"*).

---

## Give Lumi Your Own Personality (`SOUL.md`)

Lumi separates the **open-source core** from your **private personality & goals**:

1. Copy [`docs/SOUL.example.md`](docs/SOUL.example.md) to `personal/SOUL.md` (already in `.gitignore`) or `%APPDATA%\Lumi\SOUL.md`.
2. Optionally add `USER.md` next to it describing what you're building and how you like to work.
3. Restart a session — Lumi loads your soul automatically on every chat without ever committing personal details to git.

---

## Using Lumi

| Action | How |
|---|---|
| Start or stop a session | **Shift + Caps Lock** (or **Ctrl + Alt + K**, configurable in Settings) |
| Give a request | Talk, then pause — or type directly in the pill |
| Interrupt / redirect mid-task | Keep talking (*"actually, grab the second one"*) |
| Work side-by-side | **Settings → Work in → Its own browser**, or say *"use your own browser"* |
| Run two browser threads at once | While Blue works, say *"also open Reddit"* or *"Orange, check GitHub"* |
| Save images / read pages fast | In browser mode, say *"download the top 14 images here"* or *"summarize this page"* |
| Build something | Say *"build me a..."* — hands off to Codex or Claude Code |
| Personal low-friction mode | **Settings → Trust mode → Full** |
| Stop immediately | Say *"stop"*, double-tap **Escape**, or press the activation shortcut |

---

## Architecture at a Glance

```
 you speak (on-device Parakeet) ──► instant command check (0 ms, no AI)
                                          │
                                          ▼ (if AI needed)
 screenshot (1088px) + UIA controls ──► Codex / Claude CLI (your existing plan)
                                          │ streams one JSON action per line
                                          ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │ • Own browser (CDP): clicks, typing, DOM extraction, batch downloads │
  │ • Desktop mode (UIA + SendInput): real apps + second screen          │
  │ • Coding-agent handoffs (build.py), agent board & MCP server         │
  └─────────────────────────────────────────────────────────────────────┘
```

Key modules in `lumi/`:
- **`pilot.py`** — streaming JSON action protocol, token-efficient loop, safety & trust checks
- **`browser.py`**, **`ghost.py`**, **`lanes.py`** — isolated browser lanes (Blue & Orange), CDP `extract`, and parallel `download_urls`
- **`codex.py`**, **`providers.py`** — ephemeral local `codex app-server` & Claude CLI drivers with 8-turn screenshot refresh and effort scaling
- **`soul.py`**, **`memory.py`**, **`notes.py`** — gitignored `SOUL.md` / `USER.md` personality loader, daily notes, and per-app rules
- **`listen.py`**, **`talk.py`**, **`wispr.py`** — on-device streaming speech recognition (Parakeet), Supertonic voice replies, and optional Wispr Flow bridge
- **`build.py`**, **`agents.py`**, **`api.py`**, **`mcp.py`**, **`usage.py`** — coding-agent handoffs, live session board, token-protected loopback API, stdio MCP server, and plan-limit meter
- **`instant.py`**, **`elements.py`**, **`workspace.py`**, **`ink.py`** — zero-AI instant commands, Windows UI Automation snapshots, desktop control, and screen annotations
- **`native/hooks`**, **`native/fast`** — optional Rust keyboard/mouse hooks and fast screenshot/resize helpers

---

## Safety & Privacy

Lumi asks for screen access separately for each workspace and AI provider. Switching to Whole screen requires your input. A coding agent must get your approval to start a browser task and cannot change Lumi settings or write notes.

Use **Go ahead** on the review card to approve the displayed action. It waits until you decide. Builds, batch downloads, saved settings, reminders, queued tasks and proposed notes require review. Saying *"remember call me Sam"* can save that exact global note directly. Notes record whether you supplied the exact text or approved a model suggestion.

- **Standard trust by default:** Refuses terminals, PowerShell, Registry, Task Manager, and credential prompts; pauses on risky actions; never types into password fields. Users can opt into **Full Trust** mode in Settings on their own machine (payments and permanent delete shortcuts still pause).
- **SSRF-safe downloads:** Batch downloads accept public `http://` and `https://` URLs only (blocking loopback and private network IPs) and save only inside `~/Downloads/Lumi/`.
- **Local-first speech & logs:** On-device speech never leaves your PC. Task logs (`%LOCALAPPDATA%\Lumi\lumi.log`) never store screenshots, audio, or typed text.
- **No credential scraping:** Logins stay inside the official Codex / Claude CLIs. Local loopback API (`127.0.0.1` only) requires a random local token.
- **Private soul:** `personal/` is gitignored so your personal `SOUL.md` and `USER.md` never leak into public commits.

---

## Run from source

Install 64-bit Python 3.12, then run these commands from the repository root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe start.py
```

Or build a portable Windows executable (`dist\Lumi`):

```powershell
.\.venv\Scripts\python.exe build.py
```

`build.py` also compiles the optional Rust accelerators in `native/hooks` and `native/fast` when [Rust](https://rustup.rs) is installed. Set `LUMI_PYTHON_HOOKS=1` or `LUMI_PYTHON_FAST=1` to force the pure-Python fallbacks.

With Inno Setup 6 installed, run `build.py --installer` with the same Python interpreter to also produce `dist/LumiSetup.exe`, `dist/Lumi-windows-x64.zip`, and `dist/SHA256SUMS.txt`.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Unit tests make no network calls and send no real mouse/keyboard input.

## License

[MIT](LICENSE). Portions derived from Freefall keep their MIT notice in [`lumi/freefall/LICENSE`](lumi/freefall/LICENSE).
