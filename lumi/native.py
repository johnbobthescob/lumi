"""Native (Rust) helpers, loaded with ctypes. Optional: Python fallbacks remain.

native/hooks builds lumi_hooks.dll: the global keyboard and mouse hooks on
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
        yield Path(getattr(sys, "_MEIPASS", here)) / "lumi" / "bin" / "lumi_hooks.dll"
    # From source, a fresh cargo build wins over the copy build.py made.
    yield here.parent / "native" / "hooks" / "target" / "release" / "lumi_hooks.dll"
    yield here / "bin" / "lumi_hooks.dll"


def hooks():
    """The hooks library, or None (not built, or LUMI_PYTHON_HOOKS=1)."""
    if _lib:
        return _lib[0]
    with _lock:
        if _lib:
            return _lib[0]
        lib = None
        if os.environ.get("LUMI_PYTHON_HOOKS") != "1":
            for path in _candidates():
                if path.is_file():
                    try:
                        candidate = c.CDLL(str(path))
                        candidate.lumi_start.argtypes = [c.c_ssize_t, c.c_size_t]
                        candidate.lumi_start.restype = c.c_int
                        if hasattr(candidate, "lumi_stop"):
                            candidate.lumi_stop.argtypes = []
                            candidate.lumi_stop.restype = None
                        for name in ("lumi_chord", "lumi_watch_mouse", "lumi_uia_focus", "lumi_quick"):
                            if not hasattr(candidate, name):  # an older DLL without the quick tap
                                continue
                            getattr(candidate, name).argtypes = [c.c_int]
                            getattr(candidate, name).restype = None
                        candidate.lumi_idle_ms.restype = c.c_uint64
                        for name in ("lumi_keys", "lumi_mouse", "lumi_escapes"):
                            getattr(candidate, name).restype = c.c_uint32
                        lib = candidate
                        break
                    except (OSError, AttributeError):
                        continue
        _lib.append(lib)
        return lib
