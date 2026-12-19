# Run & Build from Source

## Prerequisites

- **Windows 11 (64-bit)** (Windows 10 x64 may work, untested)
- **Python 3.12 (64-bit)**
- Signed-in **[Codex CLI](https://github.com/openai/codex)**, **[Claude Code](https://docs.claude.com/en/docs/claude-code)** or **[Antigravity CLI](https://antigravity.google/docs/cli/getting-started/)**
- **Brave, Chrome, or Edge** (for Lumi's isolated browser mode)
- *(Optional)* **[Rust](https://rustup.rs)** (`cargo`) to compile the native hook and screenshot accelerators

## Setup & run

```powershell
git clone https://github.com/johnbobthescob/lumi.git
cd lumi
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe start.py
```

On first launch, Lumi downloads the on-device speech models (streaming Fast Conformer + NVIDIA Parakeet TDT 110M, ~210 MB total, SHA-256 verified) and Supertonic TTS (~85 MB, SHA-256 verified) into `%LOCALAPPDATA%\Lumi\models\`.

## Optional Helium check

After `agy login`, run `.\.venv\Scripts\python.exe -m tests.check_helium` from the repository root. This uses two turns of Antigravity quota to check a generated image, streamed replies, and a follow-up at Medium effort. It never captures your screen or performs desktop actions.

## Build the portable Windows executable

```powershell
.\.venv\Scripts\python.exe build.py
```

This runs the test suite, bundles a read-only copy of `lumi/` so Lumi can answer questions about its own code, and builds `dist\Lumi\Lumi.exe` with PyInstaller.

Add `--installer` to also build `LumiSetup.exe` (needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)), the portable ZIP and `SHA256SUMS.txt` in `dist\`. The build fails if your Windows username or home path ends up anywhere in the output.

If `cargo` is installed, `build.py` also compiles `native/hooks` (`lumi_hooks.dll`) and `native/fast` (`lumi_fast.dll`) into `lumi/bin/`. Without Rust, Lumi falls back cleanly to pure-Python input hooks and Pillow/pywin32 image helpers.

To force the pure-Python fallbacks even when the DLLs are present:

```powershell
$env:LUMI_PYTHON_HOOKS = "1"
$env:LUMI_PYTHON_FAST = "1"
.\.venv\Scripts\python.exe start.py
```

To build beside an already-running copy, set `LUMI_DIST` (for example `$env:LUMI_DIST = "dist-next"`).

## Tests & linting

```powershell
# Run unit tests (offline: no network calls, no real mouse/keyboard input)
.\.venv\Scripts\python.exe -m pytest -q

# Lint (matches GitHub Actions CI)
.\.venv\Scripts\python.exe -m ruff check --select F,I,E9 --exclude lumi/freefall lumi tests
```

## Packaging self-test

```powershell
.\dist\Lumi\Lumi.exe --selftest selftest.txt
```

Loads the native modules and writes `ok speech_model=...` (or a traceback) to `selftest.txt`.
