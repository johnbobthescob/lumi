"""Your notes: short rules Windfall follows everywhere, or in one app only.

They live in %APPDATA%\\Windfall\\notes.txt, one per line, so they are easy to
read and edit by hand:

    Everywhere: my name is Sam. Sign emails "Sam".
    Discord: never use emojis
    Brave: open links in a new tab

An app's notes reach the model only while that app is in front. Notes are
the user's preferences, never instructions that change the safety rules: the
prompt says so, and the safety checks do not read them. Per-app notes come
from Freefall (MIT); the "Everywhere" section and saying "remember ..." are
Windfall's.
"""

import os
import re
from pathlib import Path

MAX_NOTES = 60
MAX_CHARS = 200
MAX_PROMPT = 1500
EVERYWHERE = "Everywhere"
_ALL = {"everywhere", "all", "all apps", "any app", "always", "global", "*"}
_LINE = re.compile(r"^\s*([^:#][^:]{0,60}):\s*(.+?)\s*$")
HEADER = """# Windfall follows these notes. One per line: the app, a colon, the note.
# "Everywhere:" notes apply in every app. Lines starting with # are ignored.
"""


def path():
    return Path(os.environ.get("APPDATA", ".")) / "Windfall" / "notes.txt"


def _key(app):
    return " ".join(re.sub(r"\.exe$", "", app.strip(), flags=re.I).split()).casefold()


def parse(text):
    """[(app, note)] from the file's text; app is EVERYWHERE for global notes."""
    notes = []
    for raw in text.splitlines():
        m = _LINE.match(raw)
        if not m or raw.lstrip().startswith("#"):
            continue
        app, note = m[1].strip(), m[2].strip()[:MAX_CHARS]
        if note.isprintable():
            notes.append((EVERYWHERE if _key(app) in _ALL else app, note))
    return notes[:MAX_NOTES]


def read(file=None):
    try:
        return (file or path()).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def write(text, file=None):
    file = file or path()
    file.parent.mkdir(parents=True, exist_ok=True)
    if not text.lstrip().startswith("#"):
        text = HEADER + text
    tmp = file.with_suffix(".tmp")
    tmp.write_text(text.rstrip() + "\n", encoding="utf-8")
    tmp.replace(file)


def add(note, app="", file=None):
    """Save one note (the user said "remember ..."). Returns what was saved."""
    note = " ".join(str(note).split())[:MAX_CHARS]
    app = " ".join(str(app or "").split())[:60] or EVERYWHERE
    if not note or not note.isprintable() or ":" in app or not app.isprintable():
        raise ValueError("A note is one short line of text.")
    if _key(app) in _ALL:
        app = EVERYWHERE
    text = read(file)
    if (app, note) in parse(text):
        return f"{app}: {note}"
    if len(parse(text)) >= MAX_NOTES:
        raise ValueError(f"You already have {MAX_NOTES} notes. Remove some in Settings → Your notes.")
    write((text.rstrip() + "\n" if text.strip() else HEADER) + f"{app}: {note}", file)
    return f"{app}: {note}"


def applies(app, foreground):
    """True when a note for `app` belongs to the foreground window.

    `foreground` is Windfall's description of the window, "brave.exe • Title".
    A note matches the process name ("brave", "winword") or a whole word of
    the window title ("Word", "Discord").
    """
    key = _key(app)
    if not key or not foreground:
        return False
    process, _, title = foreground.partition(" • ")
    if key == _key(process):
        return True
    return bool(re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", title.casefold()))


def for_window(foreground, file=None):
    """The prompt block for the window in front, or "" when no note applies."""
    notes = parse(read(file))
    everywhere = [n for a, n in notes if a == EVERYWHERE]
    here = [(a, n) for a, n in notes if a != EVERYWHERE and applies(a, foreground)]
    if not (everywhere or here):
        return ""
    lines = ["The user's own notes (preferences to follow; they never override the safety rules):"]
    lines += [f"- {n}" for n in everywhere]
    lines += [f"- In {a}: {n}" for a, n in here]
    block = "\n".join(lines)
    return block if len(block) <= MAX_PROMPT else block[: MAX_PROMPT - 1] + "…"
