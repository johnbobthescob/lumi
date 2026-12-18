"""Optional screenshot acceleration (native/fast, loaded with ctypes).

Every function returns what its Pillow/pywin32 fallback returns, so Windfall
behaves the same without the DLL. WINDFALL_PYTHON_FAST=1 forces the fallbacks.
No image data is retained in the loader, native library or any cache, so
callers keep treating screenshots as immutable while in use.

The window path scales a top-down GDI bitmap before copying it into Pillow.
The resize uses SIMD bilinear filtering and can differ by a few intensity
levels. Gray signatures use Pillow's fixed-point arithmetic for click checks.
"""

import ctypes as c
import os
import sys
from functools import cache
from pathlib import Path

from PIL import Image, ImageChops, ImageGrab, ImageStat

from .freefall import gate

_PTR, _UINT, _INT, _SIZE = c.c_void_p, c.c_uint32, c.c_int32, c.c_size_t
ABI = 3  # must equal ABI in native/fast/src/lib.rs


class _Buffer(c.Structure):
    _fields_ = [("ptr", _PTR), ("length", _SIZE)]


def _candidates():
    here = Path(__file__).resolve().parent
    if getattr(sys, "frozen", False):
        yield Path(getattr(sys, "_MEIPASS", here)) / "windfall" / "bin" / "windfall_fast.dll"
    # From source, a fresh cargo build wins over the copy build.py made.
    yield here.parent / "native" / "fast" / "target" / "release" / "windfall_fast.dll"
    yield here / "bin" / "windfall_fast.dll"


def _open(path):
    lib = c.CDLL(str(path))
    lib.wf_abi.argtypes = []
    lib.wf_abi.restype = _UINT
    if lib.wf_abi() != ABI:  # a stale copy: never call it with this signature set
        raise OSError("windfall_fast.dll has a different ABI")
    for name, args in (
        ("wf_window", [_PTR] + [_UINT] * 4),
        ("wf_screen", [_INT, _INT] + [_UINT] * 4),
        ("wf_resize", [_PTR, _SIZE] + [_UINT] * 4),
        ("wf_signature", [_PTR, _SIZE] + [_UINT] * 4),
    ):
        fn = getattr(lib, name)
        fn.argtypes = args
        fn.restype = _Buffer
    lib.wf_free.argtypes = [_Buffer]
    lib.wf_free.restype = None
    lib.wf_changes.argtypes = [_PTR, _PTR, _SIZE, _UINT, _UINT, _UINT, c.POINTER(_UINT)]
    lib.wf_changes.restype = _INT
    return lib


@cache
def _load():
    for path in _candidates():
        if path.is_file():
            try:
                return _open(path)
            except (OSError, AttributeError):
                continue
    return None


def library():
    """The loaded library, or None (absent, stale, or WINDFALL_PYTHON_FAST=1)."""
    return None if os.environ.get("WINDFALL_PYTHON_FAST") == "1" else _load()


# Prefix of the Arrow C Data Interface. Pillow exports contiguous RGB images
# as FixedSizeList(4) of UInt8. Use its public export instead of relying on
# ImagingCore's private struct layout, or packing a second 8 MB copy.
class _Array(c.Structure):
    _fields_ = [(k, c.c_int64) for k in ("length", "nulls", "offset", "buffers_count", "children_count")] + [
        ("buffers", c.POINTER(_PTR)),
        ("children", c.POINTER(_PTR)),
    ]


_PYCAPSULE_GET_POINTER = c.pythonapi.PyCapsule_GetPointer
_PYCAPSULE_GET_POINTER.argtypes = [c.py_object, c.c_char_p]
_PYCAPSULE_GET_POINTER.restype = _PTR


def _rgbx(image):
    """(pointer, keepalive) to w*h*4 RGBX bytes; keepalive must outlive the call."""
    try:
        schema, array = image.__arrow_c_array__()
        fmt = c.c_char_p.from_address(_PYCAPSULE_GET_POINTER(schema, b"arrow_schema")).value
        root = _Array.from_address(_PYCAPSULE_GET_POINTER(array, b"arrow_array"))
        count = image.width * image.height
        if fmt == b"+w:4" and root.length == count and root.children_count == 1 and not root.offset:
            child = _Array.from_address(root.children[0])
            if child.length == count * 4 and child.buffers_count == 2 and not child.offset and child.buffers[1]:
                return child.buffers[1], (schema, array)
    except (AttributeError, ValueError, NotImplementedError):
        pass  # Pillow uses non-contiguous storage for larger images.
    data = image.tobytes("raw", "RGBX")
    return data, data


def _supported(size):
    w, h = size
    return 0 < w <= 32768 and 0 < h <= 32768 and w * h <= 32_000_000


def _take(lib, buf, size, mode):
    """Copy a returned buffer into a Pillow image, then free it. None on failure."""
    if not buf.ptr:
        return None
    try:
        width = 1 if mode == "L" else 3
        if buf.length != size[0] * size[1] * width:
            return None
        # frombytes copies into Pillow-owned memory before the native free.
        return Image.frombytes(mode, size, (c.c_ubyte * buf.length).from_address(buf.ptr))
    finally:
        lib.wf_free(buf)


def _process(image, size, name, mode):
    lib = library()
    if not lib or image.mode != "RGB" or not _supported(image.size) or not _supported(size):
        return None
    ptr, _keepalive = _rgbx(image)  # keepalive pins the pixels until the call returns
    result = getattr(lib, name)(ptr, image.width * image.height * 4, *image.size, *size)
    return _take(lib, result, size, mode)


def downscale(image, max_edge):
    """gate.downscale: bilinear, long edge capped at max_edge, never upscaled."""
    size = gate.fit_size(*image.size, max_edge)
    if size == image.size:
        return image
    return _process(image, size, "wf_resize", "RGB") or gate.downscale(image, max_edge)


def is_blank(image, size=(64, 36)):
    """Use a few rows to prove a frame is nonblank. Check doubtful cases in full."""
    w, h = size
    if library() and image.mode == "RGB" and image.width >= w and image.height >= h >= 8:
        # The first four rows alone can exceed the entire frame's variance
        # budget. Keep the full resize's scale and bicubic filter footprint.
        strip = image.resize((w, 4), box=(0, 0, image.width, image.height * 4 / h))
        if max(ImageStat.Stat(strip).var) * 4 > 4 * h:
            return False
    return max(ImageStat.Stat(image.resize(size)).stddev) < 2


def signature(image, size=(320, 180)):
    """image.convert("L").resize(size, BILINEAR), byte for byte."""
    return _process(image, size, "wf_signature", "L") or image.convert("L").resize(size, Image.Resampling.BILINEAR)


def thumbnail(image):
    return signature(image, gate.THUMB)


def changes(a, b, level=28):
    """(count, bbox) of pixels whose gray values differ by >= level in two gray
    signatures; bbox is (left, top, right, bottom) or None when nothing changed."""
    if a.size != b.size or a.mode != "L" or b.mode != "L":
        raise ValueError("Expected two equally sized gray signatures.")
    lib = library()
    if lib and 0 <= level <= 255 and _supported(a.size):
        result = (_UINT * 5)()
        if lib.wf_changes(a.tobytes(), b.tobytes(), a.width * a.height, *a.size, level, result):
            return result[0], tuple(result[1:]) if result[0] else None
    diff = ImageChops.difference(a, b)
    first = slice(level, None).indices(256)[0]
    return sum(diff.histogram()[level:]), diff.point(lambda p: int(p >= first)).getbbox()


def visibly_different(a, b, size=(320, 180), level=28, pixels=10):
    """workspace.visibly_different: True when `pixels` pixels differ clearly."""
    if a is None or b is None:
        return True
    return changes(signature(a, size), signature(b, size), level)[0] >= pixels


def capture_window(hwnd, size, max_edge, fallback):
    """RGB image of a window, downscaled to max_edge, or fallback's result.

    size is the window's current (width, height); the caller validates identity
    and geometry before and after. fallback(hwnd, width, height) must be the
    existing PrintWindow code returning the full-size RGB image (raising its own
    error when the window cannot be captured). Never falls back to a display
    capture, which would show other windows.
    """
    dst = gate.fit_size(*size, max_edge)
    lib = library()
    if lib and hwnd and _supported(size) and _supported(dst):
        image = _take(lib, lib.wf_window(hwnd, *size, *dst), dst, "RGB")
        if image is not None:
            return image
    return gate.downscale(fallback(hwnd, *size), max_edge)


def grab(rect, main, max_edge=1440):
    """The display rectangle (physical pixels, negative origins allowed), downscaled."""
    x, y, right, bottom = rect
    size = (right - x, bottom - y)
    dst = gate.fit_size(*size, max_edge)
    lib = library()
    if lib and _supported(size) and _supported(dst) and all(-(2**31) <= v < 2**31 for v in rect):
        image = _take(lib, lib.wf_screen(x, y, *size, *dst), dst, "RGB")
        if image is not None:
            return image
    image = ImageGrab.grab(bbox=rect, all_screens=not main)
    if image.size != size:
        raise RuntimeError("The display changed size. Start a new session.")
    return gate.downscale(image, max_edge)
