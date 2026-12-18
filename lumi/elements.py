"""Bounded UI Automation snapshots. No COM interfaces leave the worker thread."""

import ctypes
import ctypes.wintypes
import json
import os
import threading
import time
from dataclasses import dataclass
from queue import Queue

import comtypes
import comtypes.client
import win32gui
import win32process

uia = comtypes.client.GetModule("UIAutomationCore.dll")
_ROLES = {
    getattr(uia, f"UIA_{name}ControlTypeId"): name.lower()
    for name in (
        "Button",
        "Edit",
        "CheckBox",
        "RadioButton",
        "ComboBox",
        "ListItem",
        "MenuItem",
        "TabItem",
        "Hyperlink",
        "TreeItem",
        "SplitButton",
        "Slider",
        "DataItem",
        "Spinner",
        "ScrollBar",
        "Thumb",
    )
}


@dataclass
class Element:
    id: int
    role: str
    name: str
    value: str
    rect: tuple[int, int, int, int]
    centre: tuple[int, int]
    runtime_id: tuple
    layer: str = ""  # "menu" or "popup" when it sits in an open menu or popup over the app


def _centre(rect, view_rect, image_size):
    l, t, r, b = rect
    x, y = (l + r) // 2, (t + b) // 2
    left, top, right, bottom = view_rect
    w, h = image_size
    if l < r and t < b and left <= x < right and top <= y < bottom and min(w, h) > 0:
        return (x - left) * w // (right - left), (y - top) * h // (bottom - top)


def _text(s):
    return " ".join(s.split())[:60] if isinstance(s, str) else ""


def _rect(node):
    r = node.CachedBoundingRectangle
    return r.left, r.top, r.right, r.bottom


def _request(client):
    request = client.CreateCacheRequest()
    request.TreeScope = uia.TreeScope_Subtree
    # Raw view keeps password ancestors even if they aren't controls.
    request.TreeFilter = client.RawViewCondition
    for prop in (
        "ControlType",
        "Name",
        "BoundingRectangle",
        "IsPassword",
        "IsEnabled",
        "IsOffscreen",
        "RuntimeId",
        "ProcessId",
    ):
        request.AddProperty(getattr(uia, f"UIA_{prop}PropertyId"))
    return request


def _controls(root, deadline):
    stack = [root]
    while stack:
        if time.monotonic() >= deadline:
            raise TimeoutError
        node = stack.pop()
        if node.CachedIsPassword or node.CachedProcessId == os.getpid():
            continue
        role = _ROLES.get(node.CachedControlType)
        if role and node.CachedIsEnabled and not node.CachedIsOffscreen:
            yield role, node
        children = node.GetCachedChildren()
        if children:
            stack.extend(children.GetElement(i) for i in reversed(range(children.Length)))


def _collect(root, view_rect, image_size, deadline, start=1, layer="", limit=80, prefer=""):
    matches = []
    for role, node in _controls(root, deadline):
        rect = _rect(node)
        centre = _centre(rect, view_rect, image_size)
        if centre is not None:
            matches.append((rect, centre, role, node))
    want = prefer.casefold()
    matches.sort(key=lambda m: (not (want and want in (m[3].CachedName or "").casefold()), m[0][1], m[0][0]))
    result = []
    for i, (rect, centre, role, node) in enumerate(matches[:limit], start):
        if time.monotonic() >= deadline:
            return []
        # A subtree cache of ValueValue would request secrets before pruning.
        # Only query individual editable fields that survived the ancestor check.
        value = ""
        if role in ("edit", "combobox", "spinner"):
            try:
                value = _text(node.GetCurrentPropertyValue(uia.UIA_ValueValuePropertyId))
            except comtypes.COMError:
                value = ""
        try:
            rid = node.GetCachedPropertyValue(uia.UIA_RuntimeIdPropertyId)
            name = _text(node.CachedName)
        except comtypes.COMError:
            continue
        result.append(Element(i, role, name, value, rect, centre, tuple(rid), layer))
    return result


def _eligible(hwnd):
    return (
        hwnd
        and win32gui.IsWindowVisible(hwnd)
        and not win32gui.IsIconic(hwnd)
        and win32process.GetWindowThreadProcessId(hwnd)[1] != os.getpid()
    )


TOOLTIPS = {"tooltips_class32", "Xaml_WindowedPopupClass_Tooltip"}


_USER32 = ctypes.WinDLL("user32", use_last_error=True, winmode=0x800)
_USER32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT]
_USER32.GetAncestor.restype = ctypes.wintypes.HWND


def layers(hwnd, view_rect):
    """Open menus and popups drawn over `hwnd`, topmost first.

    On Windows a context menu, a dropdown or an Electron/Chromium popup is its
    own top-level window, so a snapshot of the app window alone misses it and
    the model clicks the control behind it. Freefall lists open menus first
    for the same reason (MIT).
    """
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    root = _USER32.GetAncestor(hwnd, 3)
    above = []
    win32gui.EnumWindows(lambda h, _: above.append(h), None)  # front to back
    if hwnd not in above:
        return []
    found = []
    for h in above[: above.index(hwnd)]:
        try:
            if not win32gui.IsWindowVisible(h) or win32gui.IsIconic(h):
                continue
            owner = win32process.GetWindowThreadProcessId(h)[1]
            kind = win32gui.GetClassName(h)
            popup = win32gui.GetWindowLong(h, -16) & 0x80000000
            if owner == os.getpid() or kind in TOOLTIPS or not popup:
                continue
            # A classic menu, or a popup owned by this app window (a dropdown,
            # a context menu). Free-floating windows of the same app (an
            # overlay, a mini player) are not "on top" of what the user is doing.
            if kind != "#32768" and (owner != pid or _USER32.GetAncestor(h, 3) != root):
                continue
            l, t, r, b = win32gui.GetWindowRect(h)
            if r - l < 8 or b - t < 8 or r <= view_rect[0] or l >= view_rect[2] or b <= view_rect[1] or t >= view_rect[3]:
                continue
            found.append((h, "menu" if kind == "#32768" else "popup"))
        except win32gui.error:
            continue
    return found[:3]


def _snapshot(client, deadline, hwnd, view_rect, image_size, prefer=""):
    if not _eligible(hwnd):
        return []
    result = []
    try:
        on_top = layers(hwnd, view_rect)
    except win32gui.error:
        on_top = []
    for h, kind in on_top:
        if len(result) >= 25:  # leave room for the app's own controls
            break
        try:
            root = client.ElementFromHandleBuildCache(h, _request(client))
            found = _collect(root, view_rect, image_size, deadline, len(result) + 1, kind, 25 - len(result))
        except comtypes.COMError:
            continue
        if kind == "popup" and any(e.role == "menuitem" for e in found):
            for e in found:
                e.layer = "menu"
        result.extend(found)
    try:
        root = client.ElementFromHandleBuildCache(hwnd, _request(client))
    except comtypes.COMError:
        return result
    return result + _collect(root, view_rect, image_size, deadline, len(result) + 1, prefer=prefer)


def _valid(client, deadline, hwnd, element):
    if not _eligible(hwnd):
        return False
    try:
        roots = _roots(hwnd, element)
    except win32gui.error:
        return False
    for root_hwnd in roots:
        try:
            if _valid_in(client, deadline, root_hwnd, element):
                return True
        except comtypes.COMError:
            continue
    return False


def _valid_in(client, deadline, hwnd, element):
    root = client.ElementFromHandleBuildCache(hwnd, _request(client))
    for role, node in _controls(root, deadline):
        if (
            role == element.role
            and tuple(node.GetCachedPropertyValue(uia.UIA_RuntimeIdPropertyId)) == element.runtime_id
        ):
            return _text(node.CachedName) == element.name and all(
                abs(a - b) <= 5 for a, b in zip(_rect(node), element.rect)
            )
    return False


# A provider can hang inside BuildCache. Allow one outstanding job, never queue
# stale work or spawn more threads behind it. A daemon won't delay shutdown.
_jobs = Queue()
_busy = threading.Lock()
_thread = None


def _worker():
    initialized = False
    client = None
    while True:
        fn, args, deadline, result, done = _jobs.get()
        try:
            if not initialized:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
                initialized = True
            if client is None:
                client = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
            if time.monotonic() < deadline:
                result.append(fn(client, deadline, *args))
        except TimeoutError:
            pass  # budget hit is normal on complex trees; keep the COM client warm
        except Exception:  # noqa: BLE001 - worker must never die and deadlock _busy
            client = None
        finally:
            _busy.release()
            done.set()


def _bounded(budget, fallback, fn, *args):
    global _thread
    deadline = time.monotonic() + budget
    # A timed wait can overshoot by a Windows timer tick (~16 ms).
    wait_until = deadline - 0.020
    if time.monotonic() >= wait_until or not _busy.acquire(blocking=False):
        return fallback
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_worker, daemon=True, name="Lumi UIA")
        _thread.start()
    done = threading.Event()
    result = []
    _jobs.put((fn, args, deadline, result, done))
    if done.wait(max(0, wait_until - time.monotonic())) and result and time.monotonic() < deadline:
        return result[0]
    return fallback


def snapshot(hwnd, view_rect, image_size, budget=0.15, prefer="") -> list[Element]:
    """Return numbered controls for the supplied window, or [] if unavailable.

    Controls whose name contains `prefer` (the last thing found) come first.
    """
    return _bounded(budget, [], _snapshot, hwnd, view_rect, image_size, prefer)


def still_valid(element, hwnd) -> bool:
    """Check identity and geometry within hwnd. Caller must still check focus."""
    return _bounded(0.15, False, _valid, hwnd, element)


def _roots(hwnd, element):
    if not element.layer:
        return [hwnd]
    return [h for h, _ in layers(hwnd, (-(1 << 30), -(1 << 30), 1 << 30, 1 << 30))]


def _locate(client, deadline, hwnd, element):
    """The live UIA node for a listed element, or None."""
    for root_hwnd in _roots(hwnd, element):
        try:
            root = client.ElementFromHandleBuildCache(root_hwnd, _request(client))
            for role, node in _controls(root, deadline):
                if role == element.role and tuple(node.GetCachedPropertyValue(uia.UIA_RuntimeIdPropertyId)) == element.runtime_id:
                    return node
        except comtypes.COMError:
            continue
    return None


def _pattern(node, pattern_id, interface):
    unknown = node.GetCurrentPattern(pattern_id)
    return unknown.QueryInterface(interface) if unknown else None


# How each kind of control is pressed without the mouse. List items and tree
# items are left to real clicks: selecting one is not the same as clicking it.
_PRESS = {
    "button": "invoke",
    "splitbutton": "invoke",
    "menuitem": "invoke",
    "hyperlink": "invoke",
    "checkbox": "toggle",
    "radiobutton": "select",
    "tabitem": "select",
}


def _oneshot(fn, budget):
    """Run fn(client, started, cancel) on a fresh COM thread.

    Pressing a button that opens a modal dialog can block inside Invoke until
    the dialog closes, so this never uses the shared worker. Returns
    (finished, result); a call that never started is cancelled for good.
    """
    started, cancel, done, out = threading.Event(), threading.Event(), threading.Event(), []
    gate = threading.Lock()

    def run():
        inited = False
        client = None
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            inited = True
            client = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)

            def begin():
                with gate:
                    if cancel.is_set():
                        return False
                    started.set()
                    return True

            out.append(fn(client, begin))
        except (comtypes.COMError, OSError, win32gui.error, ValueError, TypeError, TimeoutError) as exc:
            out.append(exc)
        finally:
            client = None
            if inited:
                comtypes.CoUninitialize()
            done.set()

    threading.Thread(target=run, daemon=True, name="Lumi press").start()
    finished = done.wait(budget)
    if not finished:
        with gate:
            if not started.is_set():
                cancel.set()
    if finished:
        return True, out[0] if out else None
    return False, started.is_set()


def press(element, hwnd, budget=0.9):
    """Press a listed control through UI Automation: no pointer, no focus change.

    Returns a note when pressed, or None when the caller should click instead.
    """
    how = _PRESS.get(element.role)
    if not how or not _eligible(hwnd):
        return None

    def act(client, begin):
        node = _locate(client, time.monotonic() + 0.5, hwnd, element)
        if node is None or not node.CurrentIsEnabled:
            return None
        if how == "toggle":
            pattern = _pattern(node, uia.UIA_TogglePatternId, uia.IUIAutomationTogglePattern)
            call = pattern and pattern.Toggle
        elif how == "select":
            pattern = _pattern(node, uia.UIA_SelectionItemPatternId, uia.IUIAutomationSelectionItemPattern)
            call = pattern and pattern.Select
        else:
            pattern = _pattern(node, uia.UIA_InvokePatternId, uia.IUIAutomationInvokePattern)
            call = pattern and pattern.Invoke
        if not call or not begin():
            return None
        call()
        return "pressed directly, no mouse"

    finished, result = _oneshot(act, budget)
    if not finished:
        return "pressed directly; it may have opened a dialog" if result else None
    return result if isinstance(result, str) else None


def _find(client, deadline, hwnd, text, begin):
    want = " ".join(text.split()).casefold()
    root = client.ElementFromHandleBuildCache(hwnd, _request(client))
    l, t, r, b = _rect(root)
    best = None
    lists = []
    stack = [root]
    while stack:
        if time.monotonic() >= deadline:
            break
        node = stack.pop()
        if node.CachedIsPassword or node.CachedProcessId == os.getpid():
            continue
        if node.CachedControlType in _LISTS:
            lists.append(node)
        name = " ".join((node.CachedName or "").split())
        folded = name.casefold()
        if want and want in folded and len(name) <= 200:
            role = _ROLES.get(node.CachedControlType, "text")
            nl, nt, nr, nb = _rect(node)
            # Some toolkits (Qt) never flag scrolled-away items as offscreen.
            away = bool(node.CachedIsOffscreen) or not (l <= (nl + nr) // 2 < r and t <= (nt + nb) // 2 < b)
            # exact, then starts-with, then contains; controls before plain
            # text; things already on screen before things scrolled away
            rank = (folded != want, not folded.startswith(want), role == "text", away, len(name))
            if best is None or rank < best[0]:
                best = (rank, role, name, node, away)
        children = node.GetCachedChildren()
        if children:
            stack.extend(children.GetElement(i) for i in reversed(range(children.Length)))
    if best is None:
        return _find_virtual(lists, text, deadline, begin)
    _, role, name, node, away = best
    scrolled = False
    if away:
        pattern = _pattern(node, uia.UIA_ScrollItemPatternId, uia.IUIAutomationScrollItemPattern)
        if pattern and begin():  # never scroll after the caller gave up waiting
            pattern.ScrollIntoView()
            scrolled = True
    return role, name[:80], away, scrolled


_LISTS = {uia.UIA_ListControlTypeId, uia.UIA_DataGridControlTypeId, uia.UIA_TreeControlTypeId, uia.UIA_TableControlTypeId}


def _find_virtual(lists, text, deadline, begin):
    """Long lists (Explorer, Settings) only expose rows that are on screen.

    Ask each list for an item by its exact name, then bring it into existence
    and into view. Explorer hides file extensions, so try the bare name too.
    """
    text = " ".join(text.split())
    names = [text] + ([text.rsplit(".", 1)[0]] if "." in text else [])
    for node in lists[:4]:
        if time.monotonic() >= deadline:
            return None
        container = _pattern(node, uia.UIA_ItemContainerPatternId, uia.IUIAutomationItemContainerPattern)
        if not container:
            continue
        for name in names:
            try:
                item = container.FindItemByProperty(None, uia.UIA_NamePropertyId, name)
            except comtypes.COMError:
                item = None
            if not item or not begin():
                continue
            virtual = _pattern(item, uia.UIA_VirtualizedItemPatternId, uia.IUIAutomationVirtualizedItemPattern)
            if virtual:
                virtual.Realize()
            scroll = _pattern(item, uia.UIA_ScrollItemPatternId, uia.IUIAutomationScrollItemPattern)
            if scroll:
                scroll.ScrollIntoView()
            role = _ROLES.get(item.CurrentControlType, "item")
            return role, " ".join((item.CurrentName or name).split())[:80], True, bool(virtual or scroll)
    return None


def find(hwnd, text, budget=1.5):
    """Search the whole window, including parts scrolled out of view, for `text`.

    Returns (role, name, was_offscreen, scrolled_into_view) or None. Scrolling
    uses the app's own UI Automation support, not the mouse or page scripts.
    """
    if not _eligible(hwnd) or not text.strip():
        return None

    def act(client, begin):
        return _find(client, time.monotonic() + budget - 0.15, hwnd, text, begin)

    finished, result = _oneshot(act, budget)
    return result if finished and isinstance(result, tuple) else None


def table(elements) -> str:
    return "\n".join(
        f"#{e.id} {e.role} {json.dumps(e.name, ensure_ascii=False)} ({e.centre[0]},{e.centre[1]})"
        + (f" (in open {e.layer})" if e.layer else "")
        for e in elements
    )
