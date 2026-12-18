<p align="center">
  <img src="docs/banner.jpg" alt="Windfall: AI voice control for Windows" width="100%">
</p>

<p align="center">
  <a href="../../releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/johnbobthescob/windfall?color=50f5a6&label=release"></a>
  <img alt="Windows 11" src="https://img.shields.io/badge/Windows-11-0b1018?logo=windows11&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-0b1018?logo=python&logoColor=white">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-0b1018"></a>
</p>

<p align="center"><b>Talk to your Windows PC and let an AI model drive it, on its own side, while you keep working on yours.</b></p>

Press **Shift + Caps Lock**, say what you want ("open YouTube and find the latest OpenAI video"), and Windfall's model looks at the screen and uses a mouse and keyboard to get it done. Let it use **its own browser** with its own pointer, so your mouse, keyboard and windows stay yours, or let it drive your whole screen. Talk over it any time ("wait, no, the second one") and it adjusts mid-task.

Windfall runs on the AI subscription you already have. It drives your signed-in **Codex** CLI (ChatGPT plan) or **Claude Code** CLI, so there are no API keys to manage.

<p align="center">
  <img src="docs/pill.png" alt="Windfall's pill: listening, working and a finished reply" width="420">
</p>

> Windfall is an independent open-source project. It is not affiliated with or endorsed by OpenAI, Anthropic or Wispr. It builds on ideas and code from [Freefall](https://github.com/walidboulanouar/freefall) (MIT).

## Features

- **Hands-free voice that keeps up.** The built-in live recognizer runs on your PC and shows your words as you speak; pause and it goes. A second on-device model (Parakeet) then re-reads what you said in about 0.1–0.2 s, for accurate final text with punctuation. Keep talking while it works ("no, the second one") and it adjusts the task in flight instead of starting over. Wispr Flow, Windows speech and audio-capable Codex models also work.
- **Works alongside you.** Settings → Work in → **Its own browser** gives it a separate Brave window (on your second screen if you have one) with its own drawn pointer. It clicks and types only there, over the browser's DevTools connection, so you keep using your PC at full speed. Say "play 2048 while I work" or "use your own mouse" and it switches by itself.
- **Real computer use.** Opens any installed app straight from the Start menu's own list (or switches to it if it's already open), navigates browsers, switches windows, clicks, drags, scrolls, types and presses any shortcut or rapid key sequence (yes, it can play 2048). There's no per-app code.
- **Fast.** Simple commands ("scroll down", "again", "a little more", "page down", "next tab", "find", "click", "next song", "go to youtube dot com", "open Spotify", "press ctrl t") run instantly with no model call. Scrolls land under your mouse. Everything else streams: each action runs the moment the model writes it, simple requests finish in one turn, and the conversation is warmed up while you talk.
- **Clicks what it means.** Buttons and fields in the app in front are listed for the model by number, so it can click "#12" instead of guessing pixels. An open menu or dropdown is listed first, so it clicks what is on top. In desktop apps a listed button, checkbox, tab or menu item is pressed directly through Windows UI Automation in about 30 ms, without moving your pointer; websites still get real mouse clicks, so they see a person, not a script.
- **Finds things instead of hunting.** The model can ask for a control or text by name ("Pricing", "winver.exe"). Windfall searches the whole window, including parts scrolled out of view and long Explorer-style lists, scrolls it into view through the app's own accessibility support (no page scripts), and lists it first.
- **Two agents at once.** Choose Settings → Work in → Its own browser. Blue and Orange can work in separate Brave windows with their own pointers and conversations. They share Windfall’s browser sign-ins and leave your mouse and keyboard free.
- **Works on a second screen.** Settings → Work on → Other screen puts Windfall's screenshots, clicks, border and newly opened apps on a second display (a monitor or a pen display), while you keep the main one. With one display it uses the main screen.
- **Talks back.** Replies are spoken by an on-device voice (Supertonic, 85 MB one-time download) that starts in about a third of a second. The microphone waits until it finishes, and pressing the shortcut or sending a new request cuts it off. Settings → Speak replies.
- **Knows when a click did nothing.** If a click or Enter changes nothing on screen, the model is told and the task is not reported as done.
- **Shows you, too.** Ask "where is the export button?" and it draws a ring, arrow or box on screen (only you see it).
- **Remembers context.** Follow-ups like "now play the second one" or "go back" work, and long sessions stay fast.
- **Knows its own code.** Ask "how do you handle interruptions?" and it can read and search its own source to answer, read-only. It can't change its own code or safety rules.
- **Keeps a log.** Each request, step, reply and error goes to `%LOCALAPPDATA%\Windfall\windfall.log` (about 1 MB, never screenshots, audio or what it typed), so problems can be diagnosed.
- **Your notes.** Say "remember that in Discord I never use emojis", or edit Settings → Your notes. Notes for an app apply only while it is in front; "Everywhere" notes always apply. They live in `%APPDATA%\Windfall\notes.txt`.
- **Asks only when it matters.** Ordinary clicks and typing never prompt. Sending and similar steps show a short countdown you can cancel; payments and permanent deletes wait for your OK.
- **Pick your model.** Choose any model your Codex account offers. Speed **Auto** uses Codex's Fast tier whenever it costs no extra usage.
- **Make it yours.** Configure the border's color, glow and opacity (or turn it off), the pill's corner, and the activation shortcut.

## Requirements

- Windows 11, 64-bit (Windows 10 may work but is untested)
- One of:
  - [Codex CLI](https://github.com/openai/codex) signed in with your ChatGPT account (recommended)
  - [Claude Code](https://docs.claude.com/en/docs/claude-code) signed in
- Optional: [Wispr Flow](https://wisprflow.ai) for the best hands-free dictation

## Install

1. Download **Windfall-windows-x64.zip** from [Releases](../../releases).
2. Unzip it anywhere and run **Windfall.exe**. Keep the `_internal` folder next to it.
3. Click the model name to choose your model, and the gear to choose your voice input.
4. Press **Shift + Caps Lock** and start talking.

The build is not code-signed, so Windows SmartScreen may warn on first launch. Choose **More info → Run anyway**, or build it yourself (below).

## Using it

| Action | How |
|---|---|
| Start or stop a session | **Shift + Caps Lock**. Ctrl + Alt + K also works, and you can change it in settings. |
| Give a request | Just talk, then pause. Or type in the pill. |
| Change your mind mid-task | Just say it ("actually, the blue one"). The pill shows "Heard …" as you speak. |
| Let it work while you work | Settings → Work in → **Its own browser**, or say "do it while I work" |
| Start a second browser task | While Blue works, say “also open YouTube” or “Orange, open GitHub”. Say “Blue, scroll down” or “Orange, stop” to address one agent. Unnamed corrections go to the last agent you started or addressed. Double-tap **Escape** or press the activation shortcut to stop both. |
| Take over | Use the mouse or keyboard. Windfall pauses until you stop, then looks again and carries on. |
| Stop a task | Say "stop", double-tap **Escape**, or press the activation shortcut |
| Faster responses | Settings → Model speed: **Auto** (default) uses the Fast tier when it's free for your model; **Fast** always does (may use more of your plan). |
| Snappier voice | Settings → Pause before sending → **Quick** |

The first time you use desktop mode, Windfall asks for permission to send screenshots of your main display to your chosen model. It remembers your answer.

### Voice input options

| Option | What it uses | Notes |
|---|---|---|
| **Windfall live • on device** | A streaming speech model on your PC ([sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx), NeMo FastConformer, English), then NVIDIA Parakeet TDT 110M for the final text | Words appear as you speak; the request goes about half a second after you stop. One-time 210 MB download, verified by SHA-256. Audio never leaves your PC. Lets you talk over a running task to adjust it. |
| **Wispr Flow • hands-free** (default when Flow is installed) | The installed Wispr Flow app and your subscription | Windfall triggers Flow's hands-free shortcut (Ctrl + Win + Space), detects your pause and reads the transcript. Keep that Flow shortcut enabled. |
| **Windows • on device** | Built-in Windows speech recognition | Offline, no account needed |
| **Codex • direct audio** | An audio-capable Codex model | The model hears you directly. Uses plan limits. |
| **Wispr • native API** | Wispr's developer API | Needs `WISPR_API_KEY` and developer billing |
| **OpenAI • paid API** | OpenAI transcription | Needs `OPENAI_API_KEY` and API billing |
| **Keyboard only** | — | Microphone off |

## How it works

```
 you speak ──► transcript ──┐
                            ▼
 screenshot + window list ──► model (Codex / Claude Code, your login)
                            │   streams one JSON action per line:
                            │   {"note":"Opening Brave"}
                            │   {"do":"open","app":"Brave"}
                            │   {"do":"go","url":"youtube.com"}
                            │   {"say":"Here's YouTube.","next":"done"}
                            ▼
 each action runs as soon as its line arrives ──► screen settles ──► look again if needed
```

- **`windfall/pilot.py`**: the agent loop and the action protocol. Model output is parsed as data and never executed as code.
- **`windfall/instant.py`**: the small grammar of commands that run without a model.
- **`windfall/browser.py`**: Windfall's own browser window, driven over DevTools with no page scripts, with its own pointer (`ghost.py`).
- **`windfall/source.py`** and **`windfall/log.py`**: read-only access to its own source, and the local task log.
- **`windfall/workspace.py`**: screen capture, the window list and real mouse and keyboard input via `SendInput`.
- **`windfall/launcher.py`**: the Start menu's installed-app list for `open`.
- **`windfall/elements.py`**: the numbered UI Automation control table (bounded to ~150 ms), direct presses and whole-window find.
- **`windfall/screens.py`**: which display Windfall works on.
- **`windfall/talk.py`**: spoken replies with the on-device Supertonic voice.
- **`windfall/native.py`** and **`native/hooks`**: the global keyboard and mouse hooks, in Rust on their own thread, so your typing and pointer never wait on Python (with Python's main thread busy, a key press took 640 ms through the old Python hook and 16 ms through the Rust one). Without a Rust build, Windfall falls back to Python hooks.
- **`windfall/ink.py`**: the click-through drawing overlay, excluded from screen capture.
- **`windfall/listen.py`**: on-device streaming speech recognition, plus the Parakeet finishing pass.
- **`windfall/notes.py`**: your notes, everywhere or per app.
- **`windfall/codex.py`**: a private, ephemeral conversation with the local `codex app-server`, with streaming, mid-turn steering (`turn/steer`), turn cancellation and the Fast tier.
- **`windfall/wispr.py`**: the Wispr Flow hands-free bridge and Wispr API streaming.
- **`windfall/app.py`, `live.py`, `drive.py`, `overlay.py`**: the Qt launcher, pill, border and session flow.

Pointer actions are only accepted for the current screenshot. After anything that changes the screen, the model must look again before clicking. Failures go back to the model as feedback so it can try another way.

## Safety and privacy

- Screenshots of the display Windfall works on (or only its own browser page, in browser mode) and open window titles go to the model you selected, under that provider's data policies. Close anything private before starting a task.
- Windfall never types into password fields. It refuses to operate terminals, PowerShell, Run, the registry, Task Manager or credential prompts.
- Steps the model flags as hard to undo, and clicks on buttons that read like Send, Delete or Post, show a 4-second countdown you can cancel. Payments, purchases and permanent deletes always wait for your explicit OK.
- Touching the mouse or keyboard pauses a running task; double-tap Escape or say "stop" to end it. Completed actions can't be undone, so stay nearby and avoid financial or irreversible work.
- Windfall checks GitHub for a newer release at startup and every six hours (an anonymous request) and offers it in the tray menu. It never updates itself.
- Windfall never reads credential files. Logins and usage limits are handled by the official CLIs. With Wispr Flow selected, Windfall reads Flow's local history database (read-only) to pick up your latest transcript.
- Settings are stored in the Windows registry under `HKCU\Software\Windfall`.
- The task log stays on your PC in `%LOCALAPPDATA%\Windfall`. Delete it any time.

## Build from source

Use 64-bit Python 3.12 on Windows:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe start.py          # run from source
.\.venv\Scripts\python.exe build.py          # tests + portable build in dist\Windfall
```

`build.py` also builds the Rust input hooks in `native/hooks` when [Rust](https://rustup.rs) is installed (the `x86_64-pc-windows-gnu` toolchain works without Visual Studio). Set `WINDFALL_PYTHON_HOOKS=1` to use the Python hooks instead.

`Launch.cmd` runs the packaged build if present, and otherwise sets up the virtual environment and runs from source.

### Tests

- `pytest` runs the unit tests. They make no network calls and send no input.
- Scripts in `tests/check_*.py` are live Windows checks. Close Windfall and set `PYTHONPATH` to the repo root first.
  - `check_engine.py` and `check_focus.py` drive a disposable practice window with real input, but a scripted model. No network.
  - `check_drive.py`, `check_codex_speed.py` and `check_conversation.py` call a real Codex model and **use your plan quota**. They send only a practice-window image or a synthetic image.

## Contributing

Issues and pull requests are welcome. Please keep the action protocol data-only, keep safety checks narrow but strict, and add a unit test for new actions. Run `ruff check` and `pytest` before submitting.

## License

[MIT](LICENSE). Portions derived from Freefall (commit `e927745`) keep their MIT notice in [`windfall/freefall/LICENSE`](windfall/freefall/LICENSE).
