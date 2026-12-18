"""Query the official installed Codex client. No API key or auth-file access."""

import json
import subprocess as sp
import tempfile
from threading import Timer

from .providers import CODEX, HIDDEN, codex_restrictions, executable

# Models whose Fast tier Codex lists without an "increased usage" warning.
FAST_FREE = set()


def models():
    with (
        tempfile.TemporaryDirectory(prefix="lumi-catalog-") as cwd,
        sp.Popen(
            [executable(CODEX), "app-server", "--stdio", *codex_restrictions()],
            cwd=cwd,
            creationflags=HIDDEN,
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
        ) as proc,
    ):
        deadline = Timer(18, proc.kill)
        deadline.daemon = True
        deadline.start()

        def send(**message):
            proc.stdin.write(json.dumps(message).encode() + b"\n")
            proc.stdin.flush()

        def rpc(i, method, params):
            send(id=i, method=method, params=params)
            for line in proc.stdout:
                event = json.loads(line)
                if event.get("id") == i and "method" not in event:
                    if "error" in event:
                        break
                    return event["result"]
            raise RuntimeError("Codex couldn't list models. Check sign-in and refresh.")

        try:
            rpc(
                1, "initialize", {"clientInfo": {"name": "lumi", "title": "Lumi", "version": "0.2.0"}}
            )
            send(method="initialized")
            result = []
            cursor = None
            for i in range(2, 12):
                page = rpc(i, "model/list", {"cursor": cursor, "limit": 100})
                result.extend(
                    (m["model"], m["displayName"], m.get("inputModalities", []), m.get("isDefault", False))
                    for m in page["data"]
                    if not m.get("hidden")
                )
                for m in page["data"]:
                    tiers = m.get("serviceTiers") or []
                    if any(
                        t.get("id") == "priority" and "increased usage" not in str(t.get("description", "")).lower()
                        for t in tiers
                    ):
                        FAST_FREE.add(m["model"])
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            return result
        finally:
            deadline.cancel()
            proc.terminate()
