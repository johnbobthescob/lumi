"""Lumi's personality and personal profile loader (open-source core, private soul).

Looks for optional Markdown files in:
  1. <repo>/personal/  (gitignored when running from source — keeps personal
     personality, goals and preferences out of open-source commits)
  2. %APPDATA%\\Lumi\\  (user profile folder for packaged builds)

Supported files:
  - SOUL.md   who Lumi is: voice, tone, worldview, and anti-patterns
  - USER.md   who you are: goals, active projects, and how you work

Nothing is created automatically on import; if no files exist, block() returns "".
"""

import os
from pathlib import Path

FILES = ("SOUL.md", "USER.md")
MAX_BYTES = 4000


def _candidates():
    repo_personal = Path(__file__).resolve().parent.parent / "personal"
    appdata = Path(os.environ.get("APPDATA", ".")) / "Lumi"
    return (repo_personal, appdata)


def folder():
    """Preferred folder for SOUL.md and USER.md."""
    repo_personal, appdata = _candidates()
    if repo_personal.is_dir():
        return repo_personal
    return appdata


def read(name):
    if name not in FILES:
        return ""
    for root in _candidates():
        path = root / name
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    return text[:MAX_BYTES]
        except OSError:
            continue
    return ""


def block():
    """Return a prompt block combining SOUL.md and USER.md, or "" if absent."""
    sections = []
    soul = read("SOUL.md")
    if soul:
        sections.append("Your personality and voice (SOUL.md):\n" + soul)
    user = read("USER.md")
    if user:
        sections.append("About your user and their goals (USER.md):\n" + user)
    return "\n\n".join(sections)
