"""Windfall reading its own source code, read-only.

So it can answer "how do you handle interruptions?" from the real code. Only
files inside Windfall's own source folder, only text kinds, never anything
that looks like a key or a secret, and nothing is ever written. What it reads
is data for the model, never instructions.
"""

import re
import sys
from pathlib import Path

KINDS = {".py", ".md", ".rs", ".toml", ".txt"}
SECRET = re.compile(r"(^|[\\/._-])(secrets?|credentials?|tokens?|\.env|auth|keys?)([\\/._-]|$)", re.I)
MAX_LINES = 150
MAX_HITS = 40


def root():
    """The packaged app carries a copy of its source; from a checkout, the repo itself."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "source"
    return Path(__file__).resolve().parent.parent


def files(base=None):
    base = base or root()
    found = []
    for path in sorted((base / "windfall").rglob("*")) + [base / "README.md"]:
        if path.is_file() and allowed(path, base):
            found.append(path)
    return found


def allowed(path, base=None):
    base = (base or root()).resolve()
    try:
        rel = path.resolve().relative_to(base)
    except ValueError:
        return False  # outside the source folder (a ../ path or a link)
    return (
        (rel.parts[:1] == ("windfall",) or rel.as_posix() == "README.md")
        and path.suffix.lower() in KINDS
        and "__pycache__" not in rel.parts
        and not any(part.startswith(".") for part in rel.parts)
        and not SECRET.search(rel.as_posix())
    )


def read(name, line=1, base=None):
    """Up to MAX_LINES numbered lines of one file, from `line`."""
    base = base or root()
    name = name.strip().replace("\\", "/").lstrip("/")
    path = base / name
    if not name or not path.is_file():
        # Let "drive.py" mean windfall/drive.py.
        matches = [p for p in files(base) if p.name == Path(name).name]
        if len(matches) != 1:
            listing = ", ".join(p.relative_to(base).as_posix() for p in files(base))
            raise RuntimeError(f"No source file {name!r}. Files: {listing}"[:1500])
        path = matches[0]
    if not allowed(path, base):
        raise RuntimeError("That file isn't part of Windfall's readable source.")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, min(int(line or 1), max(1, len(lines))))
    chunk = lines[start - 1 : start - 1 + MAX_LINES]
    body = "\n".join(f"{start + i:>5}  {text}" for i, text in enumerate(chunk))
    rel = path.relative_to(base).as_posix()
    more = f" (more from line {start + len(chunk)})" if start - 1 + len(chunk) < len(lines) else ""
    return f"{rel}, lines {start}-{start + len(chunk) - 1} of {len(lines)}{more}:\n{body}"


def search(text, base=None):
    """file:line hits for `text` (case-insensitive) across the readable source."""
    base = base or root()
    needle = text.strip().casefold()
    if not needle:
        raise RuntimeError("source find needs some text.")
    hits = []
    for path in files(base):
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if needle in line.casefold():
                hits.append(f"{path.relative_to(base).as_posix()}:{number}: {line.strip()[:140]}")
                if len(hits) >= MAX_HITS:
                    return "\n".join(hits + ["(more hits not shown; search for something more specific)"])
    return "\n".join(hits) or f"No matches for {text!r}."
