# Contributing to Lumi

Bug reports, focused pull requests, and documentation fixes are welcome.

## Development setup

See [docs/from-source.md](docs/from-source.md) for Python 3.12 virtual environment setup, running `start.py`, and building the optional Rust helpers (`native/hooks` and `native/fast`).

## Before opening a pull request

Run the same checks that GitHub Actions CI runs:

```powershell
# Unit tests (offline: no network calls, no real mouse or keyboard input)
.\.venv\Scripts\python.exe -m pytest -q

# Lint
.\.venv\Scripts\python.exe -m ruff check --select F,I,E9 --exclude lumi/freefall lumi tests
```

## Guidelines

- **Keep changes focused.** One bug fix or feature per PR makes review fast.
- **Add offline tests.** New behavior — especially around safety checks, parsing, browser isolation, or hooks — should come with offline unit tests.
- **Respect the safety defaults.** Do not weaken `Standard` trust protections, password-field blocks, SSRF download checks, or loopback authentication without discussing it in an issue first.
- **Keep personal files out of git.** Put local `SOUL.md` and `USER.md` files in `personal/` (gitignored) or `%APPDATA%\Lumi\`.
- **Report security issues privately.** See [SECURITY.md](SECURITY.md).
