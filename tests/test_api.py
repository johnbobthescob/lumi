import http.client
import json
import socket
import threading

import pytest

from windfall import api


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "folder", lambda: tmp_path)
    app = api.API()
    app.route("POST", "/echo/", lambda path, body: [path, body, threading.get_ident()])
    app.route("POST", "/echo/exact", lambda *_: "exact")
    app.route("GET", "/bad", lambda *_: 1 / 0)
    app.start(0)
    try:
        yield app
    finally:
        app.stop()


def fetch(server, body=b"{}", path="/echo/a", method="POST", **headers):
    conn = http.client.HTTPConnection(api.HOST, server.port, timeout=2)
    try:
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def test_local_token_and_restart(server):
    assert server.server.server_address == ("127.0.0.1", server.port)
    assert server.thread.daemon
    saved = api.settings()
    assert api.header_path().read_text() == f"X-Windfall-Token: {saved['token']}\n"
    assert fetch(server)[0] == 401
    assert fetch(server, **{api.HEADER: "oops"})[0] == 401
    server.stop()
    server.stop()
    server.start(0)
    assert server.token == saved["token"]


def test_fallback_port(server):
    server.stop()
    with socket.socket() as other:
        other.bind((api.HOST, 0))
        other.listen()
        port = other.getsockname()[1]
        server.start(port)
        assert port < server.port <= port + 31
        assert api.settings()["port"] == server.port


def test_routes_and_errors(server):
    headers = {api.HEADER: server.token}
    status, (path, body, thread) = fetch(server, b'{"ok":true}', **headers)
    assert status == 200 and path == "/echo/a" and body == {"ok": True}
    assert thread != threading.get_ident()
    assert fetch(server, path="/echo/exact?ignored", **headers) == (200, "exact")
    assert fetch(server, path="/unknown", **headers)[0] == 404
    assert fetch(server, path="/bad", method="GET", **headers)[0] == 500
    for invalid in (b"[]", b"\xff", b"{", b"null", b'{"bad":NaN}'):
        assert fetch(server, invalid, **headers)[0] == 400
    assert fetch(server, **headers, **{"Content-Length": str(api.MAX_BODY + 1)})[0] == 413
