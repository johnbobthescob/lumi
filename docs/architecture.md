# Architecture & Internals

Lumi sits between your voice (or text), your Windows browser/desktop, and your existing Codex CLI or Claude Code subscription.

## Execution flow

```text
you speak (on-device Parakeet) ──► instant command check (0 ms, no AI)
                                          │
                                          ▼ (if AI needed)
screenshot (1088 px) + UIA controls ──► Codex / Claude CLI (your existing plan)
                                          │ streams one JSON action per line
                                          ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │ • Own browser (CDP): clicks, typing, DOM extract, batch downloads    │
  │ • Whole screen (UIA + SendInput): real Windows apps + second monitor │
  │ • Coding-agent handoffs (build.py), live agent board & MCP server    │
  └──────────────────────────────────────────────────────────────────────┘
```

The model streams newline-separated JSON objects. Each action executes as soon as its JSON object finishes arriving — while the model is still writing the next line. Model output is parsed strictly as data, never executed as code.

## Key modules

| Area | Modules | Role |
|---|---|---|
| Core loop & safety | `lumi/pilot.py` | Streaming JSON action protocol, token-efficient loop, safety & trust checks |
| Parallel browser threads | `lumi/browser.py`, `lumi/ghost.py`, `lumi/lanes.py` | Isolated Brave/Chrome/Edge lanes (Blue & Orange) over CDP, `extract`, and parallel `download_urls` |
| Model drivers | `lumi/codex.py`, `lumi/providers.py` | Ephemeral local `codex app-server` & Claude CLI drivers with 8-turn thread refresh and effort scaling |
| Voice & speech | `lumi/listen.py`, `lumi/talk.py`, `lumi/wispr.py` | Two-pass on-device speech recognition (`sherpa-onnx` + NVIDIA Parakeet TDT 110M), Supertonic on-device TTS, optional Wispr Flow / Windows Speech / Codex direct audio |
| Personalization & memory | `lumi/soul.py`, `lumi/memory.py`, `lumi/notes.py` | Gitignored `SOUL.md` / `USER.md` loader, daily notes & idle folding, per-app rules |
| Coding handoffs & integrations | `lumi/build.py`, `lumi/agents.py`, `lumi/api.py`, `lumi/mcp.py`, `lumi/usage.py` | Project-scoped coding handoffs, live agent board, token-protected loopback API, stdio MCP server, plan-limit meter |
| Desktop & instant controls | `lumi/instant.py`, `lumi/elements.py`, `lumi/workspace.py`, `lumi/ink.py` | Zero-AI instant commands, Windows UI Automation snapshots, Whole-screen desktop control, on-screen annotations |
| Diagnostics & self-reading | `lumi/doctor.py`, `lumi/source.py`, `lumi/tasks.py` | **Test & repair** self-diagnostics (*"check yourself"*), read-only source inspection, and deferred task queue |
| Native Rust helpers | `native/hooks`, `native/fast` | Optional Rust DLLs (`lumi_hooks.dll`, `lumi_fast.dll`) with pure-Python fallbacks |

## Token-efficiency internals

- **Compact screenshots (1088 px):** Browser and desktop captures downscale the long edge to 1088 px and encode as JPEG before sending to the model.
- **8-turn thread refresh (`REFRESH_TURNS = 8`):** In `lumi/codex.py`, once a conversation hits 8 turns, Lumi starts a fresh ephemeral thread on the same local `app-server` process and carries forward a short text memo (plus `SOUL.md`, `USER.md`, and memory) so old screenshots don't snowball quota or latency.
- **Zero-screenshot fast path:** Brief conversational replies (`CHAT_ONLY` in `lumi/pilot.py`) skip taking a fresh screenshot on turn 0.
- **Zero-AI instant commands:** Unambiguous voice commands (*"scroll down"*, *"next tab"*, *"refresh"*, *"open Spotify"*, *"copy"*, *"paste"*, *"again"*) match locally in `lumi/instant.py` with no model call, then pass through the same action parser and safety checks.
- **Effort scaling:** Turns start at `low` reasoning effort and step up to `medium` automatically after a failed step or on turn 4+.
- **Fast browser `extract` & batch `download`:** In browser mode, Lumi can read page text, links, or image URLs straight from the DOM via CDP (`extract`) and download up to 25 public `http://` / `https://` files (up to 25 MB each, blocking loopback and private IPs) concurrently into `Downloads\Lumi\<folder>\`.

## Trust modes (`Standard` vs `Full`)

Changeable in **Settings → Trust mode** (Lumi cannot change its own trust mode or safety rules by voice):

- **`Standard` (default):**
  - Blocks terminals, PowerShell, `cmd.exe`, Registry Editor, Task Manager, credential prompts, and password managers.
  - Never types into password fields.
  - Pauses with a 4-second countdown on soft-risk actions (sending messages, posting, signing out, general deletes) and waits indefinitely for an explicit OK on payments/purchases and permanent-delete shortcuts (`Shift+Delete`, `Ctrl+Shift+Delete`).
- **`Full` (opt-in personal mode):**
  - Skips soft countdown prompts and unlocks terminals/system tools on your own machine.
  - Payments, purchases, and permanent-delete shortcuts **still** wait for an explicit OK.

## Optional Rust accelerators

Lumi ships optional Rust crates compiled into `lumi/bin/`:

- **`native/hooks` (`lumi_hooks.dll`):** Runs Windows global keyboard and mouse hooks on their own thread so your typing and cursor never wait on Python. Set `LUMI_PYTHON_HOOKS=1` to force the pure-Python fallback.
- **`native/fast` (`lumi_fast.dll`):** Accelerates window capture, SIMD bilinear resize, blank checks, and click comparisons. Set `LUMI_PYTHON_FAST=1` to force Pillow/pywin32. See [Screenshot timings](fast.md) for measured numbers.

## Other built-in tools

- **Plan-limit meter (`lumi/usage.py`):** Tracks local Codex/Claude usage logs and rate-limit windows so you can ask *"how much of my plan is left?"*
- **Task queue (`lumi/tasks.py`):** Queue tasks for later (*"later, research Rust UIA crates in Orange"*).
- **Test & repair (`lumi/doctor.py`):** Say *"check yourself"* or open **Test & repair** from Settings to probe your CLI login, speech models, browser, hooks, and audio without exposing paths or secrets.
- **Read-only self-reading (`lumi/source.py`):** Packaged builds carry a read-only copy of `lumi/` so Lumi can inspect its own code to answer questions about how it works.
