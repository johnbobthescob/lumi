"""Use the user's installed, signed-in clients. Never open credential files."""

import base64
import json
import os
import shutil
import subprocess as sp
import tempfile
import time
from pathlib import Path
from threading import Event

from .freefall.gate import encode_jpeg

CODEX = "Codex"
CLAUDE = "Claude Code"
ANTIGRAVITY = "Antigravity"
HELIUM = "gemini-helium"
LOCAL = "Local only"
CLIENTS = {CODEX: "codex", CLAUDE: "claude", ANTIGRAVITY: "agy"}
HIDDEN = sp.CREATE_NO_WINDOW


def codex_restrictions(*, writer=False):
    """Shared CLI limits for the planner, app server and project writer."""
    args = ["-c", 'web_search="disabled"', "-c", "sandbox_workspace_write.network_access=false", "-c", "mcp_servers={}"]
    disabled = ["hooks", "plugins", "apps", "multi_agent", "multi_agent_v2", "computer_use",
                "browser_use", "browser_use_external", "browser_use_full_cdp_access", "in_app_browser"]
    if not writer:
        disabled += ["shell_tool", "unified_exec", "image_generation"]
    for feature in disabled:
        args += ["--disable", feature]
    return args


class Stopped(Exception):
    pass


def check(stop):
    if stop.is_set():
        raise Stopped()


def executable(client):
    name = CLIENTS[client]
    path = shutil.which(name + ".exe")
    if not path:
        local = Path(os.environ["LOCALAPPDATA"])
        extra = {
            CLAUDE: Path.home() / ".local/bin/claude.exe",
            CODEX: local / "Programs/OpenAI/Codex/bin/codex.exe",
            ANTIGRAVITY: local / "agy/bin/agy.exe",
        }[client]
        if extra.is_file():
            path = str(extra)
    if not path and client == CODEX:
        # npm installs a .cmd shim. Launch its native x64 binary directly.
        shim = shutil.which("codex.cmd")
        prefix = Path(shim).parent if shim else Path(os.environ["APPDATA"]) / "npm"
        package = prefix / "node_modules/@openai/codex"
        for root in (package / "node_modules/@openai/codex-win32-x64", package,
                     package.parent / "codex-win32-x64"):
            binary = root / "vendor/x86_64-pc-windows-msvc/codex/codex.exe"
            if binary.is_file():
                return str(binary)
    if not path:
        raise RuntimeError(f"Install the official {client} CLI, then restart Lumi.")
    return path


def ready_clients(status):
    return [client for client in CLIENTS
            if status.get(client) and status[client] not in ("Install", "Sign in", "Check login")]


def account(client):
    if client == LOCAL:
        return "Offline"
    try:
        args = {
            CODEX: ["login", "status"],
            CLAUDE: ["auth", "status", "--json"],
            ANTIGRAVITY: ["login", "--status"],
        }[client]
        p = sp.run(
            [executable(client), *args],
            capture_output=True,
            check=False,
            timeout=12,
            creationflags=HIDDEN,
            stdin=sp.DEVNULL,
        )
        if p.returncode:
            return "Sign in"
        if client == ANTIGRAVITY:
            return "Connected"
        if client == CODEX:
            return "ChatGPT" if b"chatgpt" in (p.stdout + p.stderr).lower() else "CLI account"
        info = json.loads(p.stdout)
        return (
            (info.get("subscriptionType") or info.get("authMethod") or "Connected").title()
            if info["loggedIn"]
            else "Sign in"
        )
    except RuntimeError:
        return "Install"
    except (OSError, ValueError, KeyError, sp.TimeoutExpired):
        return "Check login"


def login(client):
    args = ["auth", "login"] if client == CLAUDE else ["login"]
    return sp.Popen([executable(client), *args], creationflags=sp.CREATE_NEW_CONSOLE)


def communicate(args, data, cwd, stop, timeout=90):
    check(stop)
    with sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, cwd=cwd, creationflags=HIDDEN) as p:
        deadline = time.monotonic() + timeout
        try:
            while True:
                check(stop)
                if time.monotonic() > deadline:
                    raise RuntimeError("Timed out. Check the connection or try a shorter request.")
                try:
                    out, err = p.communicate(data, timeout=0.12)
                    break
                except sp.TimeoutExpired:
                    data = None
        finally:
            if p.poll() is None:
                p.kill()
                try:
                    p.communicate(timeout=2)
                except sp.TimeoutExpired:
                    for stream in (p.stdin, p.stdout, p.stderr):
                        if stream:
                            try:
                                stream.close()
                            except OSError:
                                pass
        check(stop)
        if p.returncode:
            reason = (out + err).lower()
            if b"limit" in reason or b"quota" in reason:
                raise RuntimeError("The provider reported a usage limit. Check your plan.")
            if b"login" in reason or b"authentication" in reason or b"401" in reason:
                raise RuntimeError("Sign in again using the provider menu.")
            raise RuntimeError(
                f"The client exited with code {p.returncode}. Check its version and connection."
            )
        return out.decode("utf-8", errors="replace").strip()


def ask(client, prompt, image, stop: Event, model=""):
    if client == ANTIGRAVITY:
        from .antigravity import Conversation

        chat = Conversation(model or HELIUM)
        try:
            return chat.ask(prompt, image, stop)
        finally:
            chat.close()
    path = executable(client)
    with tempfile.TemporaryDirectory(prefix="lumi-") as folder:
        jpg = encode_jpeg(image, quality=88) if image is not None else None
        model_arg = ["--model", model] if model else []
        if client == CODEX:
            screen = Path(folder) / "window.jpg"
            if jpg:
                screen.write_bytes(jpg)
            result = Path(folder) / "answer.txt"
            args = [
                path,
                "exec",
                "--skip-git-repo-check",
                "--ephemeral",
                "--ignore-user-config",
                "--sandbox",
                "read-only",
                *codex_restrictions(),
                "-c",
                'model_reasoning_effort="low"',
                *model_arg,
                "-o",
                str(result),
                *(["--image", str(screen)] if jpg else []),
                "-",
            ]
            communicate(args, prompt.encode("utf-8"), folder, stop)
            if result.exists():
                return result.read_text(encoding="utf-8").strip()
            raise RuntimeError("Codex returned no answer.")
        message = {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": base64.b64encode(jpg or b"").decode("ascii"),
                        },
                    },
                    {"type": "text", "text": prompt},
                ],
            },
        }
        if not jpg:
            message["message"]["content"].pop(0)
        args = [
            path,
            "-p",
            "--restricted",
            "--strict-mcp-config",
            "--tools",
            "",
            "--no-session-persistence",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            *model_arg,
        ]
        raw = communicate(args, (json.dumps(message) + "\n").encode(), folder, stop)
        response = {}
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                response = event
        if response.get("is_error") or not response.get("result"):
            raise RuntimeError("Claude Code could not answer. Check login and plan usage.")
        return response["result"].strip()
