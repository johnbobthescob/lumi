"""Native (Rust) helpers, loaded with ctypes. Optional: Python fallbacks remain.

native/hooks builds windfall_hooks.dll: the global keyboard and mouse hooks on
their own thread, so the user's typing and cursor never wait on Python.
"""

import ctypes as c
import os
import sys
import threading
from pathlib import Path

_lib = []
_lock = threading.Lock()


def _candidates():
    here = Path(__file__).resolve().parent
    if getattr(sys, "frozen", False):
        yield Path(getattr(sys, "_MEIPASS", here)) / "windfall" / "bin" / "windfall_hooks.dll"
    # From source, a fresh cargo build wins over the copy build.py made.
    yield here.parent / "native" / "hooks" / "target" / "release" / "windfall_hooks.dll"
    yield here / "bin" / "windfall_hooks.dll"


def hooks():
    """The hooks library, or None (not built, or WINDFALL_PYTHON_HOOKS=1)."""
    if _lib:
        return _lib[0]
    with _lock:
        if _lib:
            return _lib[0]
        lib = None
        if os.environ.get("WINDFALL_PYTHON_HOOKS") != "1":
            for path in _candidates():
                if path.is_file():
                    try:
                        candidate = c.CDLL(str(path))
                        candidate.wf_start.argtypes = [c.c_ssize_t, c.c_size_t]
                        candidate.wf_start.restype = c.c_int
                        if hasattr(candidate, "wf_stop"):
                            candidate.wf_stop.argtypes = []
                            candidate.wf_stop.restype = None
                        for name in ("wf_chord", "wf_watch_mouse", "wf_uia_focus", "wf_quick"):
                            if not hasattr(candidate, name):  # an older DLL without the quick tap
                                continue
                            getattr(candidate, name).argtypes = [c.c_int]
                            getattr(candidate, name).restype = None
                        candidate.wf_idle_ms.restype = c.c_uint64
                        for name in ("wf_keys", "wf_mouse", "wf_escapes"):
                            getattr(candidate, name).restype = c.c_uint32
                        lib = candidate
                        break
                    except (OSError, AttributeError):
                        continue
        _lib.append(lib)
        return lib
