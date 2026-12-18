"""Settings the assistant may change when the user asks ("make it red").

Only what the user can change in Settings themselves, and never anything that
would lock them out or widen what Windfall may do: no consent, no safety
rules, no accounts, and the activation shortcut can't be switched off.
"""

import re

from . import heartbeat, screens, talk
from .voice import LIVE, TEXT, WINDOWS
from .wispr import FLOW

COLOURS = {
    "green": "#50f5a6", "mint": "#50f5a6", "blue": "#42d9ff", "cyan": "#42d9ff", "light blue": "#7cc8ff",
    "dark blue": "#3d6bff", "navy": "#3d6bff", "purple": "#b19aff", "violet": "#b19aff", "lavender": "#c9b8ff",
    "pink": "#ff99bc", "red": "#ff5c5c", "crimson": "#e8344e", "orange": "#ff9f43", "yellow": "#ffd84d",
    "gold": "#ffc266", "amber": "#ffc266", "white": "#f2f6fb", "grey": "#a9b4c4", "gray": "#a9b4c4",
    "teal": "#2ed3b7", "lime": "#b8f55a", "magenta": "#ff5cf0",
}
SCREEN_MODE = "Whole screen"
BROWSER_MODE = "Its own browser"
WORKSPACES = (SCREEN_MODE, BROWSER_MODE)
# "Play 2048 while I work": the user wants it on its own side, not their screen.
ALONGSIDE = re.compile(
    r"\bwhile (?:i|i'm|im|i am) (?:work|do|use|am|'m|\w+ing)\b|\bin the background\b|\balongside me\b"
    r"|\b(?:your|its) own (?:mouse|pointer|cursor|browser)\b|\bat the same time as me\b"
    r"|\bwithout (?:using|touching|taking|stealing) my (?:mouse|keyboard|screen|cursor|pc|computer)\b",
    re.IGNORECASE,
)
SHORTCUT_NAMES = ("Shift + Caps Lock", "Ctrl + Alt + K", "Ctrl + Shift + Space", "Alt + Space")


def _pick(options):
    """Match spoken words to one of `options` by their words, e.g. "top left" -> "Top left"."""

    def match(value):
        said = _words(value)
        for option, aliases in options.items():
            if said == _words(option) or said in aliases:
                return option
        # Otherwise the option or alias whose words all appear, longest first:
        # "the top left corner" -> Top left, but "lower one" never matches "on".
        heard = set(said.split())
        best, size = None, 0
        for option, aliases in options.items():
            for phrase in (_words(option), *aliases):
                words = phrase.split()
                if words and set(words) <= heard and len(words) > size:
                    best, size = option, len(words)
        if best:
            return best
        raise ValueError(f"Choose one of: {', '.join(options)}.")

    return match


def _words(value):
    return " ".join(re.sub(r"[^a-z0-9#+ ]", " ", str(value).casefold()).split())


def _colour(value):
    said = _words(value)
    if said in COLOURS:
        return COLOURS[said]
    if re.fullmatch(r"#?[0-9a-f]{6}", said):
        return "#" + said.lstrip("#")
    raise ValueError("Say a colour like red, blue, purple or orange, or a hex code like #ff5c5c.")


def _opacity(value):
    number = re.search(r"\d+", str(value))
    if not number or not 10 <= int(number.group()) <= 100:
        raise ValueError("Opacity is a percentage from 10 to 100.")
    return int(number.group())


# name -> (aliases the model may use, how to read the value, what it changes)
SETTINGS = {
    "builder": (("coding agent", "build agent"), _pick({"auto": {"automatic", "default"}, "codex": set(), "claude": {"claude code"}, "off": {"disable", "disabled"}}), "which coding agent handles builds"),
    "color": (("colour", "accent", "theme"), _colour, "the accent colour of the border and pill"),
    "style": (("border",), _pick({"Glow": {"glowing"}, "Fine": {"thin", "line"}, "Corners": {"corner"}, "Off": {"none", "hide", "hidden", "no border"}}), "the border style"),
    "opacity": (("transparency", "border opacity"), _opacity, "the border's opacity"),
    "corner": (("pill", "pill position", "position"), _pick({"Top middle": {"middle", "centre", "center", "webcam"}, "Top right": set(), "Top left": set(), "Bottom right": set(), "Bottom left": set()}), "where the pill sits"),
    "speak": (("speak replies", "talk back", "tts", "spoken replies"), _pick({talk.HIGHER: {"higher", "high", "on", "yes", "female"}, talk.LOWER: {"lower", "low", "deep", "male"}, talk.OFF: {"off", "no", "mute", "silent", "quiet"}}), "spoken replies"),
    "screen": (("work on", "display", "monitor"), _pick({screens.MAIN: {"main", "laptop", "this", "primary", "first"}, screens.OTHER: {"other", "second", "tablet", "external", "pen display"}}), "which screen Windfall works on"),
    "workspace": (("work in", "mode", "browser mode", "own browser", "own mouse", "own pointer", "own cursor"), _pick({SCREEN_MODE: {"screen", "desktop", "whole screen", "everything", "computer", "pc"}, BROWSER_MODE: {"browser", "own browser", "its own browser", "your browser", "your own browser", "brave", "own mouse", "own pointer", "own cursor", "alongside", "background"}}), "whether Windfall uses the whole screen or only its own browser"),
    "voice": (("voice input", "microphone", "mic"), _pick({FLOW: {"wispr", "flow", "wispr flow"}, LIVE: {"on device", "local", "windfall live", "live"}, WINDOWS: {"windows"}, TEXT: {"keyboard", "keyboard only", "typing", "off"}}), "how Windfall hears you"),
    "pause": (("pause before sending",), _pick({"Quick · 0.4 s": {"quick", "short", "fast"}, "Normal · 0.6 s": {"normal", "default"}, "Relaxed · 0.9 s": {"relaxed", "long", "slow"}}), "how long you can pause before it sends"),
    "speed": (("model speed",), _pick({"Auto": set(), "Standard": {"normal"}, "Fast": {"faster", "quick"}}), "the Codex speed tier"),
    "delivery": (("after speaking", "send", "sending"), _pick({"Auto-send": {"auto", "automatic", "auto send"}, "Review first": {"review", "check first", "confirm"}}), "whether requests send by themselves"),
    "checkins": (("check ins", "check-ins", "checkin", "proactive", "heartbeat", "nudges"), _pick({heartbeat.HOURLY: {"hourly", "every hour", "on", "normal", "more", "more often"}, heartbeat.TWO_HOURS: {"two hours", "2 hours", "less", "less often", "fewer"}, heartbeat.SCHEDULED: {"scheduled", "only scheduled", "reminders only", "scheduled only"}, heartbeat.OFF: {"off", "never", "stop", "none", "no"}}), "how often Windfall checks in on its own"),
    "shortcut": (("hotkey", "activation", "activate"), _pick({name: set() for name in SHORTCUT_NAMES}), "the activation shortcut"),
    "activity": (("activity memory", "timeline", "activity", "remember what i do"), _pick({"On": {"on", "yes", "resume", "start"}, "Off": {"off", "no", "pause", "stop"}}), "the local activity memory (timeline)"),
    "dictation": (("free dictation", "dictation shortcut"), _pick({"On": {"yes", "enable"}, "Off": {"no", "disable"}}), "on-device dictation with Ctrl+Win+H"),
    "quick": (("quick actions", "double tap", "right control"), _pick({"On": {"on", "yes"}, "Off": {"off", "no"}}), "quick actions on a Right Ctrl double tap"),
    "agentalerts": (("agent alerts", "coding agent alerts", "agent notifications"), _pick({"On": {"on", "yes"}, "Off": {"off", "no", "mute", "quiet"}}), "speaking when a coding agent finishes or is blocked, or CI finishes"),
}


def resolve(name, value):
    """(setting key, value to store) for a request, or raise ValueError with what is allowed."""
    said = _words(name)
    key = next((k for k, (aliases, _, _) in SETTINGS.items() if said == k or said in aliases), None)
    if key is None:
        raise ValueError("I can change: " + ", ".join(SETTINGS) + ". Other settings are for you to change.")
    if not isinstance(value, (str, int, float)) or isinstance(value, bool) or not str(value).strip():
        raise ValueError(f"{key} needs a value.")
    return key, SETTINGS[key][1](value)


def protocol_line():
    return (
        '{"do":"setting","name":"color","value":"red"}   change one of YOUR OWN (Windfall\'s) settings when the user asks: '
        "color (any colour or #hex), border Glow|Fine|Corners|Off, opacity 10-100, corner (pill position), "
        "speak (spoken replies) higher|lower|off, screen main|other, workspace screen|browser (browser = only your own Brave window, driven with your OWN pointer, so you work alongside the user without touching their mouse, keyboard or windows; screen = their real mouse, which pauses whenever they touch it. If the user asks you to use your own mouse/pointer/cursor or to work while they work, set workspace browser, never say you lack one), voice flow|live|windows|keyboard, "
        "pause quick|normal|relaxed, speed auto|standard|fast, delivery auto-send|review, "
        "checkins hourly|every 2 hours|scheduled only|off (how often you check in on your own), "
        "shortcut Shift + Caps Lock|Ctrl + Alt + K|Ctrl + Shift + Space|Alt + Space, "
        "activity on|off (local activity memory), quick on|off (Right Ctrl double-tap quick actions), "
        "dictation on|off (Ctrl+Win+H to dictate in the focused text field), "
        "builder auto|codex|claude|off (coding handoffs, auto prefers Codex), "
        "agentalerts on|off (speak when a coding agent is done or blocked, or CI/PR checks finish). It applies at once."
    )
