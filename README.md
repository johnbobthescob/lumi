<p align="center">
  <img src="docs/banner.png" alt="Lumi — voice-first AI assistant for Windows" width="100%">
</p>

<h1 align="center">
  <img src="docs/logo.svg" alt="" width="32" align="absmiddle">&nbsp;Lumi
</h1>

<p align="center">
  <b>Voice-first AI assistant for Windows — runs parallel browser threads with its own cursor and hands builds to Codex or Claude Code, while you keep using your PC.</b>
</p>

<p align="center">
  <a href="https://github.com/johnbobthescob/lumi/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/johnbobthescob/lumi?style=flat-square&color=5c4b3b"></a>
  <img alt="Windows 10/11 x64" src="https://img.shields.io/badge/Windows-10%2F11%20x64-5c4b3b?style=flat-square">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-5c4b3b?style=flat-square"></a>
</p>

---

## Why Lumi

- **Your mouse stays free.** By default (**Its own browser**), Lumi works in an isolated Brave, Chrome, or Edge window with its own drawn cursor — you keep using your mouse, keyboard, and other apps.
- **Two parallel threads (Blue & Orange).** Run two browser tasks side by side in separate tabs, or pull page text, links, and up to 25 images in one step instead of clicking one by one.
- **Hands coding jobs to Codex or Claude Code.** Ask Lumi to build an app, tool, or game and it delegates to your coding CLI in `%USERPROFILE%\Lumi Projects\<project>`, tracks sessions on a live board, and previews finished web builds in its own browser.
- **On-device voice, both ways.** Streaming speech recognition (NVIDIA Parakeet TDT 110M via `sherpa-onnx`) runs locally in ~0.1–0.2 s, and spoken replies (Supertonic) run locally too. With the default voice input, your audio never leaves your PC.
- **No API keys required.** Use your signed-in Codex CLI, Claude Code, or Google Antigravity CLI with Gemini Helium.

<p align="center">
  <img src="docs/threads.png" alt="How Lumi weaves threads: You speak to Lumi, which routes work to Blue and Orange browser threads and to Codex or Claude Code" width="88%">
</p>

<!-- TODO: add docs/demo.gif (15–25 s: hotkey → voice request → Blue/Orange thread working while the real cursor stays free). -->

## Install

**Requirements:** Windows 10/11 x64 and a signed-in [Codex CLI](https://github.com/openai/codex), [Claude Code](https://code.claude.com/docs/en/quickstart), or [Antigravity CLI](https://antigravity.google/docs/cli/getting-started/). Browser mode also needs Brave, Chrome, or Edge.

Run this in PowerShell. It installs Lumi for your account (no admin), checks the download against the release's SHA-256 checksum, and adds Lumi to the Start menu:

```powershell
irm https://raw.githubusercontent.com/johnbobthescob/lumi/main/install.ps1 | iex
```

Or download **[LumiSetup.exe](https://github.com/johnbobthescob/lumi/releases/latest/download/LumiSetup.exe)** and double-click it. A portable `Lumi-windows-x64.zip` is on the [releases page](https://github.com/johnbobthescob/lumi/releases/latest) too.

> [!NOTE]
> Lumi isn't code-signed yet, so SmartScreen may say **Windows protected your PC** the first time. Check that the file came from this repository, then choose **More info → Run anyway**. You can always [read the installer script](install.ps1) or [run from source](docs/from-source.md) instead.

**Uninstall** from Windows Settings → Apps → Lumi. Your settings and memory are kept unless you delete `%APPDATA%\Lumi`.

## Quick start

Press **Shift + Caps Lock** (configurable in Settings), talk, and pause — or type directly in the floating pill:

- *"Open Hacker News and summarize the top post."* — runs in Lumi's Blue browser thread while you keep working.
- *"Orange, check my GitHub notifications."* — spins up a second parallel thread alongside Blue.
- *"Download the top 14 images on this page."* — extracts image URLs directly from the tab and, once you approve, saves them to `Downloads\Lumi\`.
- *"Build me a snake game with arrow keys and a score."* — hands off to Codex or Claude Code once you approve, and previews it when done.
- *"Check what my coding agents are doing."* — reads Lumi's live coding-agent board.

Say *"stop"*, double-tap **Escape**, or press **Shift + Caps Lock** again to stop immediately at any time.

## Use Gemini Helium

1. Install the [Google Antigravity CLI](https://antigravity.google/docs/cli/getting-started/) and run `agy login` in PowerShell. Complete Google sign-in.
2. Open **Models and accounts** in Lumi, refresh accounts and choose **Antigravity (Helium)**. This keeps Codex and Claude available for coding jobs.
3. Use on-device voice or type a request. Helium starts at Low effort. For longer tasks or failed actions, Lumi requests Medium. Check `agy models` for model access and `agy usage` for plan limits.

## Safety & privacy

- **Browser-isolated by default.** In **Its own browser** mode, Lumi only touches its own separate browser profile (`%LOCALAPPDATA%\Lumi\browser`). If you switch to **Settings → Work in → Whole screen**, Lumi controls your real mouse and keyboard (and pauses whenever you touch them).
- **You approve what matters.** Builds, batch downloads, saved settings, reminders and suggested notes wait for you to choose **Go ahead**. Nothing risky is approved on a timer, and a web page can't approve anything for you.
- **Safe defaults (`Standard` trust).** Blocks terminals, PowerShell, Registry Editor, Task Manager, and credential prompts; never types into password fields; pauses before risky actions. Payments and permanent-delete shortcuts always wait for your explicit OK — even if you opt into **Full** trust mode in Settings.
- **What leaves your PC.** With the default on-device voice input, audio stays on your PC. Lumi sends your request, UI labels and permitted screenshots (scaled to 1088 px) to the selected provider. Antigravity can retain conversations and shared images in its own history after a Lumi session ends. Lumi’s local log (`%LOCALAPPDATA%\Lumi\lumi.log`) records action metadata only.
- **SSRF-safe downloads & loopback-only bridge.** Batch downloads allow public `http://` and `https://` URLs only and save strictly under `Downloads\Lumi\`. The local bridge binds to `127.0.0.1` with a token that changes every launch, and only your Windows account can read Lumi's data folders.

See [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

## FAQ & limitations

- **Do I need an API key?** No. Lumi uses your selected CLI login and its plan limits.
- **Does it work on macOS or Linux?** No — Lumi is Windows-only (built on Windows UI Automation and Win32 hooks). For macOS, see [Freefall](https://github.com/walidboulanouar/freefall).
- **What languages does on-device voice support?** English only right now (Parakeet TDT 110M). You can also type in the pill or switch voice input to Wispr Flow, Windows Speech, or Codex direct audio in Settings.
- **Can I run two threads in Whole screen mode?** No — parallel Blue and Orange threads require **Its own browser** mode. Whole screen mode runs one agent at a time.
- **Can I customize Lumi's tone and personality?** Yes — drop a private, gitignored `SOUL.md` (and optional `USER.md`) into `personal/` or `%APPDATA%\Lumi\`. See [Personalize Lumi](docs/personalize.md).

## Docs

- [Architecture & internals](docs/architecture.md) — streaming JSON action loop, module map, token efficiency, Rust accelerators, and trust modes
- [Personalize Lumi](docs/personalize.md) — `SOUL.md` & `USER.md`, daily memory, per-app notes, repository alerts, and voice settings
- [Coding-agent board & MCP server](docs/mcp.md) — connecting Claude Code / Codex hooks and letting coding agents hand browser tasks back to Lumi
- [Run & build from source](docs/from-source.md) — Python 3.12 setup, optional Rust builds, and offline tests
- [Screenshot timings](docs/fast.md) — benchmarks for the optional Rust screenshot accelerator
- [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## License & credits

[MIT](LICENSE). Lumi (formerly Windfall) is an independent open-source project and is not affiliated with or endorsed by OpenAI, Anthropic, or Wispr. Portions build on ideas and code from [Freefall](https://github.com/walidboulanouar/freefall) (MIT; notice kept in [`lumi/freefall/LICENSE`](lumi/freefall/LICENSE)).
