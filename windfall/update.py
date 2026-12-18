"""Tell the user when a newer Windfall release is on GitHub. Never installs anything by itself.

The check is an anonymous GET of the public releases API; it sends nothing but
the app's name and version in the User-Agent.
"""

import json
import re
import urllib.request

from . import __version__

REPO = "johnbobthescob/windfall"
API = f"https://api.github.com/repos/{REPO}/releases/latest"


def version(tag):
    return tuple(int(n) for n in re.findall(r"\d+", str(tag))[:3])


def latest(timeout=8):
    """Return (tag, page url) of the newest release, or None."""
    request = urllib.request.Request(
        API, headers={"Accept": "application/vnd.github+json", "User-Agent": f"Windfall/{__version__}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except (OSError, ValueError):
        return None
    tag, url = data.get("tag_name"), data.get("html_url")
    if not tag or not isinstance(url, str) or not url.startswith(f"https://github.com/{REPO}/"):
        return None
    return tag, url


def newer(current=__version__, timeout=8):
    found = latest(timeout)
    if found and version(found[0]) > version(current):
        return found
    return None
