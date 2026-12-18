"""A small local log of what each task did, so failures can be diagnosed.

Kept in %LOCALAPPDATA%\\Lumi\\lumi.log (about 1 MB, plus one older
file). It records task and action metadata, never requests, replies,
screenshots, audio or typed text.
It never leaves the PC.
"""

import logging
import os
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

FOLDER = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Lumi"
PATH = FOLDER / "lumi.log"
log = logging.getLogger("lumi")
_SECRET = re.compile(
    r"""(?ix)\b(?:[\w-]*(?:authorization|cookie|token|api[-_ ]?key|secret|password|passcode|session|signature)|"""
    r"""bearer|basic|key|auth)\b["']?\s*(?:[:=]\s*|\s+).+"""
)
_ACTIONS = frozenset("""
    move click double right drag scroll type key go open find switch draw point wait waited
    build builds agents queue remind correct devcheck extract download usage recall checkin
    source saved set remember check-in
""".split())


def redact(value, limit=200):
    """Strip credentials and URL parameters before truncating diagnostics or day notes."""
    text = " ".join(str(value)[:4096].split())
    text = re.sub(r"(?i)(//)[^/\s?#]*@", r"\1", text)
    text = re.sub(r"[?#]\S*", "", text)
    text = re.sub(r"(?i)\b(?:data|blob):\S+", "[redacted]", text)
    text = re.sub(r"(?i)(/(?:token|reset|invite|auth|secret)/)[^/\s]+", r"\1[redacted]", text)
    text = re.sub(r"[\w-]{32,}", "[redacted]", text)
    return short(_SECRET.sub("[redacted]", text), limit)


def step_metadata(line):
    """History doubles as model context. Never forward arbitrary text to logging."""
    if line.startswith("The user added"):
        return "Follow-up received"
    skipped = line.startswith("Skipped ")
    verb = line.removeprefix("Skipped ").partition(" ")[0]
    if verb not in _ACTIONS:
        return "Rejected" if line.startswith("Rejected:") else "Observation"
    if skipped:
        return f"Skipped {verb}"
    if line.endswith((" ok", " ok (shown below)")):
        return f"{verb} ok"
    return f"{verb} failed" if " failed:" in line else verb


def _safe_record(record):
    # Background operations can raise exceptions containing provider responses.
    if isinstance(record.args, tuple):
        record.args = tuple(type(arg).__name__ if isinstance(arg, BaseException) else arg for arg in record.args)
    record.msg, record.args = redact(record.getMessage(), 500), ()
    if record.exc_info:
        record.msg += f" ({record.exc_info[0].__name__})"
        record.exc_info = record.exc_text = None
    return True


def setup(path=PATH):
    """Start logging to `path` once. Safe to call again; never raises."""
    if log.handlers:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    except OSError:
        return  # a read-only profile shouldn't stop Lumi from starting
    handler.addFilter(_safe_record)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(threadName)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False

    def unhandled(kind, value, trace):
        log.error("Unhandled error", exc_info=(kind, value, trace))
        sys.__excepthook__(kind, value, trace)

    def unhandled_thread(args):
        if args.exc_type is not SystemExit:
            log.error("Unhandled error in %s", args.thread.name if args.thread else "a thread",
                      exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = unhandled
    threading.excepthook = unhandled_thread


def short(text, limit=160):
    """One line, trimmed: requests can be long."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
