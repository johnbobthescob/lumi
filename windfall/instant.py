"""Instant commands: a small English grammar handled without a model call.

Only whole, unambiguous requests match ("scroll down", "next tab", "open
Spotify", "press ctrl t", "again"). Anything else, including phrases that
merely start like one ("open the settings and turn on dark mode", "type a
reply to Anna"), returns None and goes to the model as usual. Matches become
ordinary protocol lines, so they pass the same parser, safety checks and
review as model output. Grammar ideas from Freefall's instant commands (MIT).
"""

import os
import re
import time

import win32gui
import win32process

from . import launcher
from .apps import process_path

LEAD = re.compile(r"^(?:(?:hey|ok|okay) )?(?:(?:lumi|windfall)[, ]+)?(?:(?:can|could|would) you )?(?:please )?(?:just )?")
TRAIL = re.compile(r"(?:,? (?:for me|please|now|thanks|thank you))+$")

BROWSERS = {
    "brave", "chrome", "msedge", "firefox", "opera", "vivaldi", "arc", "librewolf", "zen", "chromium",
    "thorium", "floorp", "waterfox", "tor", "mullvadbrowser", "yandex", "whale", "dia", "comet",
}
# Keys that mean something else outside a browser (ctrl+t is a hanging indent
# in Word, ctrl+w closes whole windows in many apps). They run instantly only
# when a known browser (or Explorer, which has tabs) is in front; anywhere
# else the phrase goes to the model.
TABBED_ONLY = {"ctrl+t", "ctrl+w", "ctrl+shift+t"}
SHORTCUTS = {
    "new tab": ("ctrl+t", "New tab"),
    "open a new tab": ("ctrl+t", "New tab"),
    "open new tab": ("ctrl+t", "New tab"),
    "close tab": ("ctrl+w", "Closed the tab"),
    "close this tab": ("ctrl+w", "Closed the tab"),
    "close the tab": ("ctrl+w", "Closed the tab"),
    "next tab": ("ctrl+tab", "Next tab"),
    "go to the next tab": ("ctrl+tab", "Next tab"),
    "switch to the next tab": ("ctrl+tab", "Next tab"),
    "previous tab": ("ctrl+shift+tab", "Previous tab"),
    "go to the previous tab": ("ctrl+shift+tab", "Previous tab"),
    "last tab": ("ctrl+shift+tab", "Previous tab"),
    "reopen tab": ("ctrl+shift+t", "Reopened the tab"),
    "reopen closed tab": ("ctrl+shift+t", "Reopened the tab"),
    "reopen the closed tab": ("ctrl+shift+t", "Reopened the tab"),
    "reopen the last tab": ("ctrl+shift+t", "Reopened the tab"),
    "go back": ("alt+left", "Went back"),
    "back": ("alt+left", "Went back"),
    "go back a page": ("alt+left", "Went back"),
    "go forward": ("alt+right", "Went forward"),
    "forward": ("alt+right", "Went forward"),
    "refresh": ("f5", "Refreshed"),
    "reload": ("f5", "Reloaded"),
    "refresh the page": ("f5", "Refreshed"),
    "reload the page": ("f5", "Reloaded"),
    "refresh this page": ("f5", "Refreshed"),
    "reload this page": ("f5", "Reloaded"),
    "refresh page": ("f5", "Refreshed"),
    "reload page": ("f5", "Reloaded"),
    "find": ("ctrl+f", "Find is open"),
    "find on page": ("ctrl+f", "Find is open"),
    "find on this page": ("ctrl+f", "Find is open"),
    "find in page": ("ctrl+f", "Find is open"),
    "open find": ("ctrl+f", "Find is open"),
    "open the find bar": ("ctrl+f", "Find is open"),
    "show the find bar": ("ctrl+f", "Find is open"),
    "search this page": ("ctrl+f", "Find is open"),
    "search the page": ("ctrl+f", "Find is open"),
    "zoom in": ("ctrl+=", "Zoomed in"),
    "zoom out": ("ctrl+-", "Zoomed out"),
    "reset zoom": ("ctrl+0", "Reset the zoom"),
    "undo": ("ctrl+z", "Undone"),
    "undo that": ("ctrl+z", "Undone"),
    "undo it": ("ctrl+z", "Undone"),
    "redo": ("ctrl+y", "Redone"),
    "copy": ("ctrl+c", "Copied"),
    "copy that": ("ctrl+c", "Copied"),
    "copy it": ("ctrl+c", "Copied"),
    "paste": ("ctrl+v", "Pasted"),
    "paste it": ("ctrl+v", "Pasted"),
    "paste that": ("ctrl+v", "Pasted"),
    "select all": ("ctrl+a", "Selected all"),
    "save": ("ctrl+s", "Saved"),
    "save it": ("ctrl+s", "Saved"),
    "save this": ("ctrl+s", "Saved"),
    "save the file": ("ctrl+s", "Saved"),
    "show desktop": ("win+d", "Here's the desktop"),
    "show the desktop": ("win+d", "Here's the desktop"),
    "full screen": ("f11", "Toggled full screen"),
    "fullscreen": ("f11", "Toggled full screen"),
    "play": ("playpause", "Play/pause"),
    "pause": ("playpause", "Play/pause"),
    "pause the music": ("playpause", "Play/pause"),
    "play the music": ("playpause", "Play/pause"),
    "next song": ("nexttrack", "Next track"),
    "next track": ("nexttrack", "Next track"),
    "skip this song": ("nexttrack", "Next track"),
    "previous song": ("prevtrack", "Previous track"),
    "previous track": ("prevtrack", "Previous track"),
    "volume up": ("volumeup", "Volume up"),
    "turn it up": ("volumeup", "Volume up"),
    "volume down": ("volumedown", "Volume down"),
    "turn it down": ("volumedown", "Volume down"),
    "mute": ("volumemute", "Toggled mute"),
    "unmute": ("volumemute", "Toggled mute"),
}
SPOKEN_KEYS = {
    "control": "ctrl", "ctl": "ctrl", "command": "ctrl", "windows": "win", "window": "win",
    "return": "enter", "escape": "escape", "esc": "escape", "space bar": "space", "spacebar": "space",
    "page down": "pagedown", "page up": "pageup", "arrow up": "up", "arrow down": "down",
    "arrow left": "left", "arrow right": "right", "up arrow": "up", "down arrow": "down",
    "left arrow": "left", "right arrow": "right", "back space": "backspace", "plus": "=", "minus": "-",
}
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "a little": 2, "a bit": 2, "a little bit": 2, "a lot": 12, "way": 12}
PAGES = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
NOT_LITERAL = re.compile(
    r"^(?:a|an|the|my|some|something|out|in|into|me|up|reply|message|email|it|this|that|what|how)\b", re.I
)
DOMAIN = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+(?:com|org|net|io|ai|dev|app|co|uk|tv|gg|me|edu|gov|so|xyz|ca|au|de|fr|nl|us|info)(?:/[\w./?=&%#-]*)?", re.I)

# Scroll arithmetic: one notch is 120 wheel units (3 lines, about 60 px at
# 100% scale). A "page" is 85% of the screen height, so a little context stays.
NOTCH_PX = 60
PAGE_FRACTION = 0.85
REPEAT_WINDOW = 15.0
_last = {}  # "scroll": (time, x, y, amount) of the last instant scroll
_MEMORY = object()


def normalize(text):
    text = " ".join(text.casefold().strip().split())
    text = text.strip(" .,!?")
    text = LEAD.sub("", text)
    return TRAIL.sub("", text).strip(" .,!?")


def centre(view):
    """The foreground window's centre in screenshot pixels, else the screen's."""
    w, h = view.image.size
    try:
        left, top, right, bottom = win32gui.GetWindowRect(view.hwnd)
        L, T, R, B = view.rect
        x = int(((left + right) / 2 - L) * w / (R - L))
        y = int(((top + bottom) / 2 - T) * h / (B - T))
        if 0 <= x < w and 0 <= y < h:
            return x, y
    except Exception:  # noqa: BLE001 - any failure falls back to the screen centre
        pass
    return w // 2, h // 2


def cursor(view):
    """The mouse pointer in screenshot pixels, or None when it is off this
    screen or over Windfall's own windows (the pill)."""
    try:
        cx, cy = win32gui.GetCursorPos()
        L, T, R, B = view.rect
        if not (L <= cx < R and T <= cy < B):
            return None
        under = win32gui.WindowFromPoint((cx, cy))
        if under and win32process.GetWindowThreadProcessId(under)[1] == os.getpid():
            return None
        w, h = view.image.size
        return int((cx - L) * w / (R - L)), int((cy - T) * h / (B - T))
    except Exception:  # noqa: BLE001 - unknown pointer: callers fall back
        return None


def front_app(view):
    """The foreground process name without .exe, or "" when unknown."""
    try:
        if not view.hwnd:
            return ""
        path = process_path(win32process.GetWindowThreadProcessId(view.hwnd)[1])
        return path.stem.lower() if path else ""
    except Exception:  # noqa: BLE001
        return ""


def is_browser(app):
    return app in BROWSERS or app.startswith(("chrome", "firefox", "msedge", "brave", "opera"))


def keys(spoken):
    from .pilot import normalize_keys

    text = spoken
    for word, key in SPOKEN_KEYS.items():
        text = re.sub(rf"\b{word}\b", key, text)
    parts = [p for p in re.split(r"[\s+]+(?:and\s+)?|\s*\+\s*", text) if p]
    if not 1 <= len(parts) <= 4:
        return ""
    try:
        return normalize_keys("+".join(parts))
    except ValueError:
        return ""


def _web_address(text):
    """"youtube dot com" / "amazon.com" -> the address, else None."""
    spoken = re.sub(r"\s+dot\s+", ".", text)
    spoken = re.sub(r"\s+slash\s+", "/", spoken)
    return spoken if DOMAIN.fullmatch(spoken) else None


def _scroll(view, pointer, amount, said, now):
    x, y = pointer or centre(view)
    amount = max(-15, min(15, amount)) or -1
    _last["scroll"] = (now, x, y, amount)
    way = "down" if amount < 0 else "up"
    return [{"note": f"Scrolling {way}"}, {"do": "scroll", "x": x, "y": y, "amount": amount},
            {"say": said or f"Scrolled {way}.", "next": "done"}]


def match(raw, view, find=launcher.find, *, pointer=_MEMORY, app=None, now=None):
    """Protocol lines for an instant request, or None to ask the model.

    `pointer` is the mouse in screenshot pixels (None: unknown; default: read
    it now). Scrolls land under the pointer, so the page you are reading
    scrolls, and a bare "click" clicks there. `app` is the foreground process
    name (default: read it from the view).
    """
    text = normalize(raw)
    now = time.monotonic() if now is None else now
    if not text or len(text) > 80:
        return None
    if (
        re.search(r"\b(?:and|then|after|but|if|when|until)\b", text)
        and not text.startswith(("type ", "write "))
        and not re.fullmatch(r"(?:press|hit|tap)(?: the)? .{1,40}?(?: key| keys)?", text)
    ):
        return None
    if pointer is _MEMORY:
        pointer = cursor(view)
    if app is None:
        app = front_app(view)

    if text in SHORTCUTS:
        combo, said = SHORTCUTS[text]
        if combo in TABBED_ONLY and not (is_browser(app) or app == "explorer"):
            return None
        return [{"note": said}, {"do": "key", "keys": combo}, {"say": said + ".", "next": "done"}]

    # "again", "keep going", "a little more", "another page": repeat the last
    # instant scroll within 15 s (a little more: half of it).
    if re.fullmatch(r"again|once more|one more time|keep going|keep scrolling|scroll more|more|"
                    r"(?:a )?(?:little|tiny|bit)(?: bit)? more|another page|one more page|next page", text):
        last = _last.get("scroll")
        if not last or not 0 <= now - last[0] <= REPEAT_WINDOW:
            if text in ("another page", "one more page", "next page"):
                return _scroll(view, pointer, -_page_notches(view), "Next page.", now)
            return None
        _, x, y, amount = last
        if "little" in text or "tiny" in text or "bit" in text:
            amount = int(amount / 2) or (1 if amount > 0 else -1)
        w, h = view.image.size
        saved = (x, y) if 0 <= x < w and 0 <= y < h else None
        return _scroll(view, pointer or saved, amount, "", now)

    m = re.fullmatch(
        r"scroll (up|down)(?: (a little bit|a little|a bit|a lot|way|more|\d+|one|two|three|four|five|six|seven|eight|nine|ten))?(?: (?:times|notches|lines))?",
        text,
    )
    if m:
        size = m[2] or ""
        amount = NUMBERS.get(size) or (int(size) if size.isdigit() else 5)
        amount = max(1, min(15, amount))
        return _scroll(view, pointer, -amount if m[1] == "down" else amount, "", now)
    m = re.fullmatch(r"(?:scroll|go|move) (up|down) (?:by )?(?:(half) (?:a |of a )?|(a|one|two|three|four|five) (?:full |whole |entire )?)(?:page|screen)s?",
                     text) or re.fullmatch(r"page (up|down)()()", text)
    if m:
        pages = 0.5 if m[2] else PAGES.get(m[3] or "a", 1)
        notches = max(1, round(_page_notches(view) * pages))
        return _scroll(view, pointer, -notches if m[1] == "down" else notches, "", now)

    m = re.fullmatch(r"(double|right)?[ -]?click(?: (?:here|there|it|that|this))?", text)
    if m:
        if pointer is None:
            return None  # the model will ask what to click
        verb = {"double": "double", "right": "right"}.get(m[1], "click")
        x, y = pointer
        said = {"double": "Double-clicked.", "right": "Right-clicked."}.get(verb, "Clicked.")
        return [{"note": said[:-1]}, {"do": verb, "x": x, "y": y}, {"say": said, "next": "done"}]

    m = re.fullmatch(r"(?:open(?: up)?|go to|visit|navigate to|launch) (.{3,80})", text)
    if m and (address := _web_address(m[1])):
        if not is_browser(app):
            return None  # the model opens a browser first
        return [{"note": f"Going to {address}"}, {"do": "go", "url": address},
                {"say": f"Opening {address}.", "next": "done"}]

    m = re.fullmatch(r"(?:open(?: up)?|launch|start|bring up|switch to|go to) (?:the )?(.{2,40}?)(?: app)?", text)
    if m and not re.search(r"[/:]|\.(?:com|org|net|io|ai)\b|\b(?:tab|window|page|website|site|folder|file|settings for)\b", m[1]):
        entry = find(m[1])
        if entry:
            return [{"note": f"Opening {entry[0]}"}, {"do": "open", "app": entry[0]},
                    {"say": f"{entry[0]} is open.", "next": "done"}]
        return None
    m = re.fullmatch(r"(?:press|hit|tap)(?: the)? (.{1,40}?)(?: key| keys)?", text)
    if m:
        combo = keys(m[1])
        if combo:
            return [{"note": "Pressing " + combo}, {"do": "key", "keys": combo}, {"say": "Done.", "next": "done"}]
        return None
    stripped_raw = re.sub(LEAD.pattern, "", raw.strip(), flags=re.IGNORECASE).strip()
    m = re.fullmatch(r"(?:type|write) (.+)", stripped_raw, re.IGNORECASE | re.DOTALL)
    if m and text.startswith(("type ", "write ")):
        body = m[1].strip()
        if body[:1] in "\"'“" and len(body) > 2:
            quoted = body[:-1] if body.endswith(("\".", "”.", "'.")) else body
            if quoted[-1:] not in "\"'”":
                return None
            literal = quoted[1:-1]
        else:
            unpolite = re.sub(r"[.!?]+$", "", body).strip()
            unpolite = re.sub(TRAIL.pattern, "", unpolite, flags=re.IGNORECASE).strip()
            if len(unpolite.split()) <= 8 and not NOT_LITERAL.match(unpolite) and not re.search(r"\b(?:in|into|on|to|for)\b", unpolite, re.IGNORECASE):
                literal = unpolite[:-1] if unpolite.endswith(".") and unpolite.count(".") == 1 else unpolite
            else:
                return None
        if literal and literal.isprintable():
            return [{"note": "Typing"}, {"do": "type", "text": literal}, {"say": "Typed it.", "next": "done"}]
    return None


def _page_notches(view):
    """Wheel notches for one page of the screen."""
    height = view.rect[3] - view.rect[1]
    return max(3, min(15, round(height * PAGE_FRACTION / NOTCH_PX)))
