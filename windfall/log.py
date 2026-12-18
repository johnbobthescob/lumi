"""A small local log of what each task did, so failures can be diagnosed.

Kept in %LOCALAPPDATA%\\Windfall\\windfall.log (about 1 MB, plus one older
file). It records requests, actions and their results, replies and errors.
Never screenshots, audio, typed text or anything from a password field.
It never leaves the PC.
"""

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

FOLDER = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Windfall"
PATH = FOLDER / "windfall.log"
log = logging.getLogger("windfall")


def setup(path=PATH):
    """Start logging to `path` once. Safe to call again; never raises."""
    if log.handlers:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    except OSError:
        return  # a read-only profile shouldn't stop Windfall from starting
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
