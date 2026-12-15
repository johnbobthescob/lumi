# Windfall

**Talk to your Windows PC and let an AI model drive it.**

Press **Shift + Caps Lock**, say what you want ("open Brave and find the latest OpenAI video on YouTube"), and Windfall's model looks at your screen and uses the mouse and keyboard to get it done. A glowing border shows when it's active, and a small pill in the corner shows what it heard and what it's doing. Move the mouse or press a key at any time to take over.

Windfall runs on the AI subscription you already have. It drives your signed-in **Codex** CLI (ChatGPT plan) or **Claude Code** CLI, so there are no API keys to manage.

> Windfall is an independent open-source project. It is not affiliated with or endorsed by OpenAI, Anthropic or Wispr. It builds on ideas and code from [Freefall](https://github.com/walidboulanouar/freefall) (MIT).

## Features

- **Hands-free voice.** Speak and pause; no Enter key. Works with Wispr Flow, Windows speech, or audio-capable Codex models.
- **Real computer use.** Opens any app through Start search, navigates browsers, switches windows, clicks, drags, scrolls, types and presses any shortcut. There's no per-app code.
- **Fast.** The model streams its actions and each one runs the moment it arrives. Simple requests finish in a single model turn, and the conversation is warmed up while you're still talking.
- **Remembers context.** Follow-ups like "now play the second one" or "go back" work. Interrupting a task keeps the conversation.
- **Asks only when it matters.** Ordinary clicks and typing never prompt. Sending, buying, deleting and similar hard-to-undo steps ask first.
- **Pick your model.** Choose any model your Codex account offers, with an optional Fast tier.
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
| Take over | Move the mouse or press any key |
| End everything | Double-tap **Escape**, or say "stop listening" |
| Faster responses | Settings → Model speed → **Fast**. This uses more of your plan. |

The first time you use desktop mode, Windfall asks for permission to send screenshots of your main display to your chosen model. It remembers your answer.

### Voice input options

| Option | What it uses | Notes |
|---|---|---|
| **Wispr Flow • hands-free** | The installed Wispr Flow app and your subscription | Windfall triggers Flow's hands-free shortcut (Ctrl + Win + Space), detects your pause and reads the transcript. Keep that Flow shortcut enabled. |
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
- **`windfall/workspace.py`**: screen capture, the window list and real mouse and keyboard input via `SendInput`.
- **`windfall/codex.py`**: a private, ephemeral conversation with the local `codex app-server`, with streaming, turn cancellation and the Fast tier.
- **`windfall/wispr.py`**: the Wispr Flow hands-free bridge and Wispr API streaming.
- **`windfall/app.py`, `live.py`, `drive.py`, `overlay.py`**: the Qt launcher, pill, border and session flow.

Pointer actions are only accepted for the current screenshot. After anything that changes the screen, the model must look again before clicking. Failures go back to the model as feedback so it can try another way.

## Safety and privacy

- Screenshots of your **main display** and open window titles go to the model you selected, under that provider's data policies. Close anything private before starting a task.
- Windfall never types into password fields. It refuses to operate terminals, PowerShell, Run, the registry, Task Manager or credential prompts.
- Steps the model flags as hard to undo, and clicks on buttons that read like Send, Buy, Pay, Delete or Post, need your approval.
- Any physical mouse movement or key press stops a running task instantly. Completed actions can't be undone, so stay nearby and avoid financial or irreversible work.
- Windfall never reads credential files. Logins and usage limits are handled by the official CLIs. With Wispr Flow selected, Windfall reads Flow's local history database (read-only) to pick up your latest transcript.
- Settings are stored in the Windows registry under `HKCU\Software\Windfall`.

## Build from source

Use 64-bit Python 3.12 on Windows:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe start.py          # run from source
.\.venv\Scripts\python.exe build.py          # tests + portable build in dist\Windfall
```

`Launch.cmd` runs the packaged build if present, and otherwise sets up the virtual environment and runs from source.

### Tests

- `pytest` runs the unit tests. They make no network calls and send no input.
- Scripts in `tests/check_*.py` are live Windows checks. Close Windfall and set `PYTHONPATH` to the repo root first.
  - `check_engine.py` and `check_focus.py` drive a disposable practice window with real input, but a scripted model. No network.
  - `check_drive.py`, `check_codex_speed.py` and `check_conversation.py` call a real Codex model and **use your plan quota**. They send only a practice-window image or a synthetic image.

## Contributing

Issues and pull requests are welcome. Please keep the action protocol data-only, keep safety checks narrow but strict, and add a unit test for new actions. Run `ruff check` and `pytest` before submitting.

## License

[MIT](LICENSE). Portions derived from Freefall (commit `dc2e9f4`) keep their MIT notice in [`windfall/freefall/LICENSE`](windfall/freefall/LICENSE).
