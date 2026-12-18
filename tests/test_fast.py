"""lumi.fast: the native library matches the Pillow/pywin32 path, falls back
cleanly, survives bad input and does not leak.

Native tests skip when native/fast has not been built. Window tests use a private
Qt pattern window parked off every display. No display is captured.
"""

import ctypes as c
import random
import threading

import pytest
from bench_fast import pattern, print_hwnd, window
from PIL import Image, ImageChops, ImageDraw, ImageStat

from lumi import fast
from lumi.freefall import gate

lib = fast.library()
native = pytest.mark.skipif(lib is None, reason="native/fast is not built")


def reference_different(a, b, size=(320, 180), level=28, pixels=10):
    """workspace.visibly_different, verbatim."""
    if a is None or b is None:
        return True
    a = a.convert("L").resize(size, Image.Resampling.BILINEAR)
    b = b.convert("L").resize(size, Image.Resampling.BILINEAR)
    return sum(ImageChops.difference(a, b).histogram()[level:]) >= pixels


def reference_blank(image, size):
    return max(ImageStat.Stat(image.resize(size)).stddev) < 2


def noise(size, seed=1, low=0, high=256):
    rng = random.Random(seed)
    data = bytes(rng.randrange(low, high) for _ in range(size[0] * size[1] * 3))
    return Image.frombytes("RGB", size, data)


def mean_error(a, b):
    assert a.size == b.size and a.mode == b.mode
    diff = ImageChops.difference(a, b)
    return max(ImageStat.Stat(diff).mean), max(hi for _, hi in diff.getextrema())


@pytest.fixture
def no_library(monkeypatch):
    """What an install without the DLL (or with a stale one) sees."""
    fast._load.cache_clear()
    monkeypatch.setattr(fast, "_candidates", lambda: iter(()))
    yield
    fast._load.cache_clear()


# --- loader ----------------------------------------------------------------


@native
def test_library_reports_abi():
    assert lib.lumi_abi() == fast.ABI


def test_python_switch_disables_library(monkeypatch):
    monkeypatch.setenv("LUMI_PYTHON_FAST", "1")
    assert fast.library() is None
    image = pattern()
    assert fast.downscale(image, 800).tobytes() == gate.downscale(image, 800).tobytes()


def test_frozen_binary_path(monkeypatch, tmp_path):
    monkeypatch.setattr(fast.sys, "frozen", True, raising=False)
    monkeypatch.setattr(fast.sys, "_MEIPASS", str(tmp_path), raising=False)
    assert next(fast._candidates()) == tmp_path / "lumi/bin/lumi_fast.dll"


def test_malformed_output_is_freed():
    released = []

    class Library:
        lumi_free = released.append

    buffer = fast._Buffer(123, 7)
    assert fast._take(Library(), buffer, (2, 2), "RGB") is None
    assert released == [buffer]


def test_absent_and_garbage_libraries_load_as_none(monkeypatch, tmp_path):
    junk = tmp_path / "lumi_fast.dll"
    junk.write_bytes(b"MZ not a library")
    fast._load.cache_clear()
    try:
        monkeypatch.setattr(fast, "_candidates", lambda: iter([tmp_path / "nope" / "lumi_fast.dll", junk]))
        assert fast._load() is None
    finally:
        fast._load.cache_clear()


@native
def test_library_with_another_abi_is_refused(monkeypatch):
    real = [p for p in fast._candidates() if p.is_file()]
    assert real
    fast._load.cache_clear()
    try:
        monkeypatch.setattr(fast, "_candidates", lambda: iter(real))
        monkeypatch.setattr(fast, "ABI", fast.ABI + 1)
        assert fast._load() is None
    finally:
        fast._load.cache_clear()
    monkeypatch.undo()
    assert fast._load() is not None


# --- fallbacks --------------------------------------------------------------


def test_every_function_falls_back_without_the_library(no_library, monkeypatch):
    assert fast.library() is None
    a = pattern().crop((0, 0, 900, 506))
    b = a.copy()
    ImageDraw.Draw(b).rectangle((300, 100, 360, 140), fill="black")
    assert fast.downscale(a, 450).tobytes() == gate.downscale(a, 450).tobytes()
    assert fast.downscale(a, 5000) is a
    assert fast.signature(a).tobytes() == a.convert("L").resize((320, 180), Image.Resampling.BILINEAR).tobytes()
    assert fast.thumbnail(a).tobytes() == gate.thumbnail(a).tobytes()
    assert fast.visibly_different(a, b) is reference_different(a, b) is True
    assert fast.visibly_different(a, a.copy()) is reference_different(a, a) is False
    assert fast.visibly_different(None, a) is True
    count, box = fast.changes(fast.signature(a), fast.signature(b))
    assert count > 0 and box is not None
    assert fast.is_blank(a, (64, 36)) is reference_blank(a, (64, 36)) is False
    assert fast.is_blank(Image.new("RGB", (900, 506), "#123456"), (64, 36)) is True

    calls = []
    sentinel = noise((200, 100))
    result = fast.capture_window(123, (200, 100), 100, lambda *args: calls.append(args) or sentinel)
    assert calls == [(123, 200, 100)]
    assert result.size == (100, 50)

    seen = []

    def fake_grab(bbox=None, all_screens=False):
        seen.append((bbox, all_screens))
        return Image.new("RGB", (bbox[2] - bbox[0], bbox[3] - bbox[1]), "#336699")

    monkeypatch.setattr(fast.ImageGrab, "grab", fake_grab)
    shot = fast.grab((-1920, 0, 0, 1080), False, 960)
    assert seen == [((-1920, 0, 0, 1080), True)] and shot.size == (960, 540)
    assert fast.grab((0, 0, 400, 300), True).size == (400, 300) and seen[-1] == ((0, 0, 400, 300), False)


def test_changes_rejects_mismatched_signatures():
    with pytest.raises(ValueError):
        fast.changes(Image.new("L", (10, 10)), Image.new("L", (10, 11)))
    with pytest.raises(ValueError):
        fast.changes(Image.new("RGB", (10, 10)), Image.new("RGB", (10, 10)))


# --- resize -------------------------------------------------------------------


@native
@pytest.mark.parametrize(
    "size,edge",
    [((1920, 1080), 1440), ((1001, 777), 500), ((777, 1001), 500), ((1080, 1920), 1440), ((3000, 40), 1440),
     ((64, 64), 63), ((2560, 1600), 1000), ((1441, 811), 1440)],
)
def test_downscale_matches_pillow(size, edge):
    image = pattern().resize(size, Image.Resampling.LANCZOS) if size[0] > 32 else noise(size)
    want, got = gate.downscale(image, edge), fast.downscale(image, edge)
    assert got.size == want.size and got.mode == "RGB"
    mean, worst = mean_error(want, got)
    assert mean < 0.5 and worst <= 8, (mean, worst)


@native
def test_downscale_keeps_colours_and_channel_order():
    for colour in [(255, 0, 0), (0, 255, 0), (0, 0, 255), (12, 200, 77), (255, 255, 255), (0, 0, 0)]:
        got = fast.downscale(Image.new("RGB", (640, 360), colour), 320)
        assert got.size == (320, 180)
        assert got.getpixel((0, 0)) == colour == got.getpixel((319, 179)) == got.getpixel((160, 90))
    half = Image.new("RGB", (640, 360), (255, 0, 0))
    half.paste((0, 0, 255), (320, 0, 640, 360))
    got = fast.downscale(half, 320)
    assert got.getpixel((10, 10)) == (255, 0, 0) and got.getpixel((310, 10)) == (0, 0, 255)


@native
def test_downscale_noop_and_unsupported_modes_use_pillow():
    image = pattern().crop((0, 0, 300, 200))
    assert fast.downscale(image, 300) is image
    for mode in ("L", "RGBA", "P"):
        other = image.convert(mode)
        got = fast.downscale(other, 150)
        assert got.mode == mode and got.tobytes() == gate.downscale(other, 150).tobytes()


@native
def test_downscale_handles_cropped_and_large_images():
    image = pattern()
    crop = image.crop((101, 53, 1301, 903))  # not the original storage
    assert mean_error(gate.downscale(crop, 600), fast.downscale(crop, 600))[0] < 0.5
    big = Image.new("RGB", (6000, 3000), "#abcdef")  # above Pillow's contiguous export size
    out = fast.downscale(big, 1500)
    assert out.size == (1500, 750) and out.getpixel((700, 300)) == (0xAB, 0xCD, 0xEF)


@native
def test_same_size_pack_is_exact():
    image = noise((123, 77), seed=5)
    ptr, _keep = fast._rgbx(image)
    again = fast._take(lib, lib.lumi_resize(ptr, 123 * 77 * 4, 123, 77, 123, 77), (123, 77), "RGB")
    assert again.tobytes() == image.tobytes()
    one = Image.new("RGB", (1, 1), (9, 8, 7))
    ptr, _keep = fast._rgbx(one)
    assert fast._take(lib, lib.lumi_resize(ptr, 4, 1, 1, 1, 1), (1, 1), "RGB").getpixel((0, 0)) == (9, 8, 7)


# --- change detection ----------------------------------------------------------


@native
@pytest.mark.parametrize("size", [(1440, 810), (800, 450), (321, 181), (400, 390), (600, 800), (97, 53), (1920, 1080)])
def test_signature_is_byte_exact(size):
    for image in (noise(size, seed=size[0]), pattern().resize(size)):
        want = image.convert("L").resize((320, 180), Image.Resampling.BILINEAR)
        got = fast.signature(image)
        assert got.mode == "L" and got.size == (320, 180) and got.tobytes() == want.tobytes()
        assert fast.thumbnail(image).tobytes() == gate.thumbnail(image).tobytes()


@native
def test_signature_upscale_and_extremes_match_pillow():
    for src, dst in [((50, 30), (320, 180)), ((1, 1), (8, 8)), ((2, 1000), (16, 12))]:
        image = noise(src, seed=3)
        assert fast.signature(image, dst).tobytes() == image.convert("L").resize(dst, Image.Resampling.BILINEAR).tobytes()
    white = fast.signature(Image.new("RGB", (640, 360), "white"), (96, 60))
    assert white.getextrema() == (255, 255)  # no 255 -> 0 wraparound from rounding


@native
def test_changes_reports_count_and_region():
    a = Image.new("L", (320, 180), 100)
    b = a.copy()
    b.paste(200, (40, 30, 70, 50))  # 30 x 20 pixels, brighter by 100
    assert fast.changes(a, b) == (600, (40, 30, 70, 50))
    assert fast.changes(a, a.copy()) == (0, None)
    b.putpixel((319, 179), 120)  # +20: below the default level, above level 20
    assert fast.changes(a, b, 28)[0] == 600
    assert fast.changes(a, b, 20) == (601, (40, 30, 320, 180))
    assert fast.changes(a, b, 0)[0] == 320 * 180
    assert fast.changes(a, b, 255) == (0, None)
    assert fast.changes(a, b, 300)[0] == 0  # out of range: Pillow path, nothing differs that much


@native
def test_changes_matches_pillow_fallback_on_random_frames(monkeypatch):
    rng = random.Random(7)
    pairs = []
    for i in range(40):
        a = noise((160, 90), seed=i, low=0, high=64)
        b = a.copy()
        for _ in range(rng.randrange(0, 4)):
            x, y = rng.randrange(0, 150), rng.randrange(0, 80)
            b.paste(tuple(rng.randrange(256) for _ in range(3)), (x, y, x + rng.randrange(1, 10), y + rng.randrange(1, 10)))
        pairs.append((a.convert("L"), b.convert("L"), rng.choice([0, 1, 10, 28, 64, 200, 255])))
    got = [fast.changes(*p) for p in pairs]
    monkeypatch.setattr(fast, "library", lambda: None)
    assert got == [fast.changes(*p) for p in pairs]


@native
def test_click_decisions_agree_with_the_python_path():
    base = pattern().crop((0, 0, 1440, 810))
    cases = []
    for box in [(350, 80, 390, 110), (10, 10, 14, 13), (700, 400, 703, 404), (0, 0, 1440, 810)]:
        changed = base.copy()
        changed.paste("black", box)
        cases.append((base, changed))
    slight = base.point(lambda v: min(255, v + 6))  # a few levels brighter everywhere: below the 28 threshold
    cases += [(base, slight), (base, base.copy()), (None, base), (base, None)]
    rng = random.Random(11)
    for i in range(30):  # random small edits near the threshold
        changed = base.copy()
        x, y, side = rng.randrange(0, 1400), rng.randrange(0, 770), rng.choice([2, 3, 4, 5, 8])
        changed.paste(tuple(rng.choice([0, 255, 100]) for _ in range(3)), (x, y, x + side, y + side))
        cases.append((base, changed))
    decisions = [fast.visibly_different(a, b) for a, b in cases]
    assert decisions == [reference_different(a, b) for a, b in cases]
    assert True in decisions and False in decisions


# --- blank frames -----------------------------------------------------------------


@native
def test_blank_check_agrees_on_clear_cases():
    flat = Image.new("RGB", (1440, 810), "#202020")
    hair = noise((1440, 810), seed=2, low=120, high=122)  # std 0.5: still blank
    assert fast.is_blank(flat, (64, 36)) and fast.is_blank(hair, (64, 36)) and fast.is_blank(flat, (100, 70))
    for image in (pattern(), noise((1440, 810), seed=3), pattern().crop((0, 0, 1440, 810))):
        for size in ((64, 36), (100, 70)):
            assert fast.is_blank(image, size) is reference_blank(image, size) is False
    # A mostly empty window with a visible control must not be called blank.
    page = Image.new("RGB", (1440, 810), "white")
    ImageDraw.Draw(page).rectangle((600, 380, 840, 440), fill="#1a73e8")
    assert fast.is_blank(page, (64, 36)) is reference_blank(page, (64, 36)) is False


@native
def test_blank_check_small_images_use_pillow():
    tiny = Image.new("RGB", (40, 20), "black")
    assert fast.is_blank(tiny, (64, 36)) is reference_blank(tiny, (64, 36)) is True


@native
def test_blank_check_includes_bottom_and_low_contrast_frames():
    for size in ((64, 36), (100, 70)):
        for shade in (4, 5, 6, 7, 20, 255):
            image = Image.new("RGB", (1440, 810))
            image.paste((shade, 0, 0), (0, 405, 1440, 810))
            assert fast.is_blank(image, size) is reference_blank(image, size)


# --- windows ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pattern_window():
    image = pattern().crop((0, 0, 1000, 600))
    with window(image) as hwnd:
        yield hwnd, image


@native
def test_window_capture_matches_printwindow_path(pattern_window):
    hwnd, image = pattern_window
    size = image.size
    want = gate.downscale(print_hwnd(hwnd, *size), 600)
    got = fast.capture_window(hwnd, size, 600, lambda *a: pytest.fail("fell back"))
    assert got.size == want.size == (600, 360) and got.mode == "RGB"
    mean, worst = mean_error(want, got)
    assert mean < 0.5 and worst <= 8, (mean, worst)
    assert got.getpixel((5, 5)) == (16, 36, 69)  # the sidebar #102445, not channel-swapped
    assert got.getpixel((172, 100)) == (238, 242, 250)  # the gap beside the sidebar, #eef2fa
    assert mean_error(gate.downscale(image, 600), got)[0] < 2  # and it is the pattern drawn


@native
def test_window_capture_without_resize_is_exact(pattern_window):
    hwnd, image = pattern_window
    got = fast.capture_window(hwnd, image.size, 4000, lambda *a: pytest.fail("fell back"))
    assert got.size == image.size
    assert got.tobytes() == print_hwnd(hwnd, *image.size).tobytes()


@native
def test_window_capture_failure_uses_the_fallback_and_never_the_screen(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("screen read")

    monkeypatch.setattr(fast.ImageGrab, "grab", refuse)
    flat = Image.new("RGB", (400, 200), "#445566")
    seen = []

    def fallback(hwnd, w, h):
        seen.append((hwnd, w, h))
        return flat

    for hwnd in (0, 0x7FFFFF0, None):  # none, a handle that is no window, missing
        seen.clear()
        got = fast.capture_window(hwnd, (400, 200), 200, fallback)
        assert seen == [(hwnd, 400, 200)] and got.size == (200, 100)
    with window(pattern().crop((0, 0, 200, 100))) as hwnd:
        pass  # destroyed: a stale handle
    seen.clear()
    assert fast.capture_window(hwnd, (200, 100), 100, fallback).size == (100, 50) and len(seen) == 1

    def broken(*args):
        raise RuntimeError("This window cannot be captured.")

    with pytest.raises(RuntimeError, match="cannot be captured"):
        fast.capture_window(0, (400, 200), 200, broken)  # the caller's own error, unchanged


@native
def test_window_capture_rejects_unsupported_sizes(monkeypatch):
    seen = []
    for size in [(0, 10), (10, 0), (40000, 10), (8000, 8000)]:
        fast.capture_window(1, size, 100, lambda *a: seen.append(a) or Image.new("RGB", (4, 4)))
    assert len(seen) == 4


@native
def test_screen_grab_falls_back_when_native_is_unsuitable(monkeypatch):
    seen = []

    def fake(bbox=None, all_screens=False):
        seen.append(bbox)
        return Image.new("RGB", (bbox[2] - bbox[0], bbox[3] - bbox[1]), "#101010")

    monkeypatch.setattr(fast.ImageGrab, "grab", fake)
    assert fast.grab((0, 0, 40000, 100), True).size == (1088, 3)  # beyond what the DLL accepts
    assert seen == [(0, 0, 40000, 100)]


# --- the C ABI under bad input ----------------------------------------------------------


@native
def test_c_abi_rejects_bad_input_without_crashing():
    good = c.create_string_buffer(8 * 8 * 4)
    ok = c.addressof(good)
    for call in (
        lambda: lib.lumi_resize(None, 0, 8, 8, 4, 4),
        lambda: lib.lumi_resize(ok, 8 * 8 * 4 - 1, 8, 8, 4, 4),  # wrong length
        lambda: lib.lumi_resize(ok, 8 * 8 * 4, 8, 8, 16, 16),  # upscale
        lambda: lib.lumi_resize(ok, 8 * 8 * 4, 8, 8, 0, 4),
        lambda: lib.lumi_resize(ok, 8 * 8 * 4, 0, 8, 4, 4),
        lambda: lib.lumi_resize(ok, 8 * 8 * 4, 40000, 8, 4, 4),
        lambda: lib.lumi_resize(ok, 8 * 8 * 4, 8, 8, 4, 0xFFFFFFFF),
        lambda: lib.lumi_signature(None, 0, 8, 8, 4, 4),
        lambda: lib.lumi_signature(ok, 8 * 8 * 4, 8, 8, 2000, 4),
        lambda: lib.lumi_signature(ok, 8 * 8 * 4, 8, 8, 0, 4),
        lambda: lib.lumi_window(None, 8, 8, 4, 4),
        lambda: lib.lumi_window(0x7FFFFF0, 8, 8, 4, 4),  # no such window
        lambda: lib.lumi_window(0x7FFFFF0, 8, 8, 16, 16),
        lambda: lib.lumi_window(0x7FFFFF0, 0, 8, 4, 4),
        lambda: lib.lumi_window(0x7FFFFF0, 40000, 40000, 4, 4),
        lambda: lib.lumi_screen(0, 0, 0, 0, 0, 0),
    ):
        buf = call()
        assert not buf.ptr and buf.length == 0
    lib.lumi_free(fast._Buffer(None, 0))  # freeing nothing is fine
    out = (c.c_uint32 * 5)()
    sig = c.create_string_buffer(64)
    s = c.addressof(sig)
    assert lib.lumi_changes(None, s, 64, 8, 8, 28, out) == 0
    assert lib.lumi_changes(s, None, 64, 8, 8, 28, out) == 0
    assert lib.lumi_changes(s, s, 64, 8, 8, 28, None) == 0
    assert lib.lumi_changes(s, s, 63, 8, 8, 28, out) == 0
    assert lib.lumi_changes(s, s, 64, 8, 8, 256, out) == 0
    assert lib.lumi_changes(s, s, 64, 0, 8, 28, out) == 0
    assert lib.lumi_changes(s, s, 64, 8, 8, 28, out) == 1 and out[0] == 0


@native
def test_screen_grab_outside_the_desktop_is_black_not_a_crash(monkeypatch):
    # The stub keeps this test from reading the real screen if the DLL declines.
    monkeypatch.setattr(fast.ImageGrab, "grab", lambda bbox=None, all_screens=False: Image.new("RGB", (100, 100)))
    got = fast.grab((-100000, -100000, -99900, -99900), False)
    assert got.size == (100, 100) and got.getextrema() == ((0, 0), (0, 0), (0, 0))


# --- leaks and threads ----------------------------------------------------------------------


def private_bytes():
    class Counters(c.Structure):
        _fields_ = [("cb", c.c_uint32), ("PageFaultCount", c.c_uint32)] + [
            (n, c.c_size_t)
            for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                      "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
                      "PrivateUsage")
        ]

    info = Counters()
    info.cb = c.sizeof(info)
    kernel = c.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = c.c_void_p
    kernel.K32GetProcessMemoryInfo.argtypes = [c.c_void_p, c.c_void_p, c.c_uint32]
    assert kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), c.byref(info), c.sizeof(info))
    return info.PrivateUsage


def gdi_objects():
    kernel, user = c.WinDLL("kernel32"), c.WinDLL("user32")
    kernel.GetCurrentProcess.restype = c.c_void_p
    user.GetGuiResources.argtypes = [c.c_void_p, c.c_uint32]
    process = kernel.GetCurrentProcess()
    return user.GetGuiResources(process, 0), user.GetGuiResources(process, 1)  # GDI, USER objects


@native
def test_no_leaks_over_many_iterations(pattern_window):
    hwnd, image = pattern_window
    frame, other = pattern().crop((0, 0, 1920, 1080)), noise((640, 360), seed=9)

    def work():
        fast.downscale(frame, 1440)
        fast.capture_window(hwnd, image.size, 600, lambda *a: pytest.fail("fell back"))
        a, b = fast.signature(frame), fast.signature(other, (320, 180))
        fast.changes(a, b)
        fast.is_blank(frame)
        lib.lumi_resize(None, 0, 1, 1, 1, 1)  # failure paths free nothing and leak nothing
        lib.lumi_window(0x7FFFFF0, 100, 100, 50, 50)

    for _ in range(10):  # warm allocators, caches and the lazy GDI state
        work()
    memory, objects = private_bytes(), gdi_objects()
    for _ in range(150):  # ~150 x 14 MB of buffers if any were kept
        work()
    assert gdi_objects() == objects
    assert private_bytes() - memory < 24 * 2**20


@native
def test_concurrent_use_from_threads():
    frames = [noise((800, 450), seed=i) for i in range(4)]
    want = [fast.downscale(f, 400).tobytes() for f in frames]
    problems = []

    def worker(i):
        try:
            for _ in range(25):
                if fast.downscale(frames[i], 400).tobytes() != want[i]:
                    problems.append(("resize", i))
                if fast.signature(frames[i]).tobytes() != frames[i].convert("L").resize((320, 180), Image.Resampling.BILINEAR).tobytes():
                    problems.append(("signature", i))
        except Exception as exc:  # noqa: BLE001
            problems.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not problems
