"""Token-authenticated loopback API. Register routes before starting.

Run start/stop on a worker. Each handler(path, body) runs on a request
thread. Emit queued Qt signals for anything that touches the GUI.
"""

import json
import os
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile

from .log import log

HOST = "127.0.0.1"
PORT = 47390
HEADER = "X-Windfall-Token"
MAX_BODY = 1024 * 1024


def reject_constant(value):
    raise ValueError("Invalid JSON number")


def folder():
    return Path(os.environ["APPDATA"]) / "Windfall"


def header_path():
    return folder() / "api-header.txt"


def settings():
    data = json.loads((folder() / "api.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid Windfall settings")  # noqa: TRY004
    port, token = data.get("port"), data.get("token")
    if type(port) is not int or not 0 < port <= 65535:
        raise ValueError("Invalid Windfall port")
    if not isinstance(token, str) or len(token) < 32 or not token.isascii() or not token.isalnum():
        raise ValueError("Invalid Windfall token")
    return data


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def _reply(self, status, value):
        try:
            data = json.dumps(value, allow_nan=False).encode()
        except (ValueError, TypeError, RecursionError):
            status, data = 500, b'{"error":"Invalid callback result"}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _handle(self):
        app = self.server.app
        token = self.headers.get(HEADER, "")
        if not token.isascii() or not secrets.compare_digest(token, app.token):
            return self._reply(401, {"error": "Unauthorized"})
        path = self.path.partition("?")[0]
        handler = app.lookup(self.command, path)
        if not handler:
            return self._reply(404, {"error": "Unknown route"})
        try:
            size = self.headers.get("Content-Length", "0")
            if "Transfer-Encoding" in self.headers or not size.isdecimal():
                raise ValueError
            if int(size) > MAX_BODY:
                return self._reply(413, {"error": "Body too large"})
            raw = self.rfile.read(int(size))
            body = json.loads(raw.decode(), parse_constant=reject_constant) if raw else {}
            if len(raw) != int(size) or not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self._reply(400, {"error": "Expected a JSON object"})
        try:
            result = handler(path, body)
        except ValueError:
            return self._reply(400, {"error": "Invalid request parameters"})
        except Exception as exc:  # noqa: BLE001 - never expose callback details to clients
            log.warning("Bridge callback failed (%s)", type(exc).__name__)
            return self._reply(500, {"error": "Windfall callback failed"})
        self._reply(200, result)

    do_GET = do_POST = do_HEAD = do_DELETE = do_PUT = do_PATCH = do_OPTIONS = _handle


class API:
    def __init__(self):
        self.routes = {}
        self.server = None
        self.port = None
        self.token = None
        self._lock = threading.Lock()

    def route(self, method, path_or_prefix, handler):
        """A trailing slash matches a prefix. Exact paths win."""
        self.routes[method.upper(), path_or_prefix] = handler

    def lookup(self, method, path):
        exact = self.routes.get((method, path))
        if exact:
            return exact
        prefixes = (p for m, p in self.routes if m == method and p.endswith("/") and path.startswith(p))
        return self.routes.get((method, max(prefixes, key=len, default=None)))

    def start(self, port=None):
        """Reuse the last port when possible so installed hooks keep working."""
        with self._lock:
            if self.server:
                return self.port
            try:
                saved = settings()
            except (OSError, ValueError):
                saved = {"port": PORT, "token": secrets.token_hex(32)}
            first = saved["port"] if port is None else port
            for candidate in range(first, min(first + 32, 65536)):
                try:
                    server = _Server((HOST, candidate), _Handler)
                    break
                except OSError:
                    if candidate == min(first + 31, 65535):
                        raise
            else:
                raise ValueError("Invalid port")
            server.app = self
            self.port, self.token = server.server_port, saved["token"]
            try:
                atomic_write(header_path(), f"{HEADER}: {self.token}\n".encode())
                data = json.dumps({"port": self.port, "token": self.token})
                atomic_write(folder() / "api.json", data.encode())
                self.thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
                self.thread.start()
                self.server = server
                return self.port
            except Exception:
                server.server_close()
                raise

    def stop(self):
        with self._lock:
            server, self.server = self.server, None
            thread = getattr(self, "thread", None)
        if server:
            server.shutdown()
            server.server_close()
            if thread:
                thread.join(timeout=2)
