"""Which display Windfall works on.

With a second display (a monitor, or a pen display over HDMI) Windfall can
work there while you keep the main one. "Other screen" falls back to the main
screen whenever only one display is connected.
"""

import win32api

MAIN = "Main screen"
OTHER = "Other screen"
CHOICES = (MAIN, OTHER)


def monitors():
    """[(device, (left, top, right, bottom) in physical pixels, primary)] for each display."""
    found = []
    try:
        displays = win32api.EnumDisplayMonitors()
    except win32api.error:
        return []
    for handle, _, _ in displays:
        try:
            info = win32api.GetMonitorInfo(handle)
        except win32api.error:
            continue
        found.append((info["Device"], tuple(info["Monitor"]), bool(info["Flags"] & 1)))
    found.sort(key=lambda m: (not m[2], m[1][0], m[1][1]))  # main first, then left to right
    return found


def pick(choice, found=None):
    """(device, rect) of the display for `choice`."""
    found = monitors() if found is None else found
    if not found:
        return "", (0, 0, win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))
    if choice == OTHER and len(found) > 1:
        return found[1][0], found[1][1]
    return found[0][0], found[0][1]


def describe(choice):
    """A short label for the settings sheet."""
    found = monitors()
    if choice == OTHER and len(found) < 2:
        return "Only one screen is connected, so Windfall uses the main one for now."
    _, (l, t, r, b) = pick(choice, found)
    return f"{r - l}×{b - t}"


def qt_screen(choice):
    """The QScreen for `choice`, falling back to the primary screen."""
    from PySide6.QtWidgets import QApplication

    device, _ = pick(choice)
    for screen in QApplication.screens():
        if screen.name() == device:
            return screen
    return QApplication.primaryScreen()
