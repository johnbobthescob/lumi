# Changelog

All notable changes to Lumi (formerly Windfall) are documented here.

## [0.6.0] — Unreleased

### Changed
- **Rebranded Windfall to Lumi** across Python modules, Rust native DLLs (`lumi_hooks.dll`, `lumi_fast.dll`), portable builds, and Windows profiles, with automatic one-time migration from `%APPDATA%\Windfall`, `%LOCALAPPDATA%\Windfall`, and `Windfall Projects`.
- **Defaulted to isolated browser mode (`Its own browser`)** so Lumi leaves your mouse, keyboard, and active windows free out of the box (existing saved workspace preferences remain intact).
- Guided first-run provider setup and automatic discovery of npm-installed Codex CLI binaries on Windows.

### Added
- **Gemini Helium** through Google Antigravity CLI in Models and accounts, with separate browser conversations and on-device dictation.
- **`SOUL.md` and `USER.md` personalization** loaded from gitignored `personal/` or `%APPDATA%\Lumi\`.
- **Trust modes (`Standard` vs `Full`)** in Settings — safe defaults out of the box, with an opt-in low-friction mode that still requires explicit OK on payments and permanent-delete shortcuts.
- **Fast browser `extract` and SSRF-safe batch `download`** to pull page text, links, or up to 25 public images/files straight into `Downloads\Lumi\` without pixel-clicking one by one.
- **Token-efficiency improvements:** compact 1088 px screenshots, 8-turn Codex thread refresh (`REFRESH_TURNS = 8`) with session memo carryover, zero-screenshot fast path for brief chat, and automatic effort scaling (`low` → `medium`).

### Security
- Every build, batch download, saved setting, reminder, queued task and model-proposed note now needs your explicit approval; risky clicks no longer auto-accept after a countdown, and keyboard submits on payment/send controls are reviewed.
- Consent is tracked per workspace and provider; a task can no longer switch Lumi into Whole screen mode.
- Blocked launcher/DevTools shortcut bypasses, `javascript:` and private-network navigation, and coding-agent web/computer-use access during builds.
- Owner-only permissions on Lumi's data and token files, a fresh bridge token every launch, and `Host`/`Origin` checks.
- Downloads validate every redirect, refuse non-public addresses, give unknown file types an inert `.download` extension, carry Mark-of-the-Web, and never overwrite each other.
- Logs keep action metadata only; build output no longer embeds the builder's home path.

### Added (install)
- One-line PowerShell installer and a per-user `LumiSetup.exe`, both with Start menu entry and uninstaller, plus `SHA256SUMS.txt`.

### Removed
- Scheduled routines, the background knowledge digest, and the 0.5 activity timeline recorder (its old database is not migrated). Repository alerts are now opt-in.

### Fixed
- Codex builder Windows sandbox/approval failure; raised explicit build usage cap; finished web builds preview in Lumi's isolated browser.
- Wispr Flow dropping longer utterances; enabled natural-language coding-agent build handoffs.
- Reliability fixes across voice input, desktop/browser control, native hooks, and background services.

---

## [0.5.0] — 2026-12-18 *(as Windfall 0.5.0)*

### Added
- **Coding-agent build handoffs:** Delegate builds by voice to Codex CLI or Claude Code inside per-project folders, reuse the project for follow-ups, and collect local browser preview errors.
- **Live coding-agent board, loopback API & MCP server:** Track Claude Code and Codex sessions via opt-in reversible hooks, and expose Lumi as a stdio MCP server (`--mcp`) over a token-authenticated `127.0.0.1` bridge.
- **On-device dictation & Right Ctrl quick actions.**
- **Local memory, planning & diagnostics:** Daily notes, idle profile folding, context-based reminders, task queue, read-only scheduled Markdown routines, workspace restore, repo/CI alerts, plan-limit usage meter, and **Test & repair** self-diagnostics.
- **Rust screenshot acceleration (`native/fast`):** Faster window capture, SIMD bilinear resize, blank detection, and click comparisons with Pillow/pywin32 fallbacks.

---

## [0.4.0] — 2026-12-18 *(as Windfall 0.4.0)*

### Added
- **Isolated browser mode & parallel agents (Blue & Orange):** Run two concurrent browser threads in separate tabs over Chrome DevTools with Lumi's own cursor while you keep using your PC.
- **On-device streaming speech & spoken replies:** Two-pass local speech recognition (`sherpa-onnx` + NVIDIA Parakeet TDT 110M) with mid-task steering, mic reconnect recovery, and local spoken replies.
- **Desktop & UI helpers:** Numbered Windows UI Automation controls, whole-window `find`, on-screen ink annotations, voice-changeable settings, per-app notes, and optional Rust global keyboard/mouse hooks (`native/hooks`).
- **Local task log & read-only self-reading:** Rotating local log (no screenshots, audio, or typed text) and read-only `source` inspection.
- Redesigned floating pill with accent glow and animations.

---

## [0.3.0] — 2026-12-15 *(as Windfall 0.3.0)*

### Added
- Initial release of voice-driven computer use for Windows backed by signed-in Codex CLI or Claude Code.
- Streamed JSON-lines action loop, session warm-up, turn cancellation that preserves context, optional Fast tier, Wispr Flow hands-free bridge, configurable border and pill, portable PyInstaller build, and GitHub Actions release workflow.
