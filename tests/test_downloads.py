import _winapi
import io
import socket
import ssl
from pathlib import Path
from unittest.mock import Mock

import pytest

from lumi import browser

PUBLIC = "93.184.216.34"


@pytest.fixture
def network(monkeypatch):
    """Run real HTTP parsing with in-memory sockets. Record every connect."""
    replies, connected, requests = [], [], []

    def resolve(host, port, type):
        ip = PUBLIC if host == "example.test" else host
        return [(socket.AF_INET, type, 6, "", (ip, port))]

    def fake_socket(*args):
        sock = Mock()
        sock.connect.side_effect = connected.append
        sock.sendall.side_effect = requests.append
        sock.makefile.side_effect = lambda *args: io.BytesIO(replies.pop(0))
        return sock

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", fake_socket)
    return replies, connected, requests


@pytest.mark.parametrize("host", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "100.64.0.1",
                                  "100.100.100.100", "[::1]", "[::ffff:100.64.0.1]", "224.0.0.1"])
def test_non_public_and_redirect_refused_before_connect(tmp_path, network, host):
    replies, connected, _ = network
    url = f"http://{host}/private"
    with pytest.raises(RuntimeError, match="private network"):
        browser.download_urls([url], dest_root=tmp_path)
    assert not connected
    replies.append(f"HTTP/1.1 302 Found\r\nLocation: {url}\r\n\r\n".encode())
    with pytest.raises(RuntimeError, match="private network"):
        browser.download_urls(["http://example.test/"], dest_root=tmp_path)
    assert connected == [(PUBLIC, 80)]
    assert not list((tmp_path / "lumi").iterdir())


def test_redirect_budget_and_relative_location(tmp_path, network):
    replies, connected, requests = network
    replies.extend([b"HTTP/1.1 307 Redirect\r\nLocation: /next\r\n\r\n"] * 6)
    with pytest.raises(RuntimeError, match="excessive redirects"):
        browser.download_urls(["http://example.test/"], dest_root=tmp_path)
    assert len(connected) == 6 and requests[1].startswith(b"GET /next ")


def test_mixed_dns_answers_and_redirect_to_non_http(tmp_path, network, monkeypatch):
    replies, connected, _ = network
    replies.append(b"HTTP/1.1 302 Redirect\r\nLocation: file:///ignored\r\n\r\n")
    with pytest.raises(RuntimeError, match="Only http"):
        browser.download_urls(["http://example.test/"], dest_root=tmp_path)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80)) for ip in (PUBLIC, "192.168.1.1")
    ])
    with pytest.raises(RuntimeError, match="private network"):
        browser.download_urls(["http://example.test/"], dest_root=tmp_path)
    assert connected == [(PUBLIC, 80)]


def test_pinned_address_host_tls_and_motw(tmp_path, network, monkeypatch):
    replies, connected, requests = network
    resolve = Mock(side_effect=[[(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]
                                for ip in (PUBLIC, "127.0.0.1")])
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    tls = []

    def wrap(context, sock, server_hostname):
        tls.append((server_hostname, context.check_hostname, context.verify_mode))
        return sock

    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    replies.append(b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n\r\nimage")
    browser.download_urls(["https://example.test/pic.exe?signature=secret#fragment"], dest_root=tmp_path)
    assert connected == [(PUBLIC, 443)] and resolve.call_count == 1
    assert b"Host: example.test\r\n" in requests[0] and b"?signature=secret HTTP" in requests[0]
    assert tls == [("example.test", True, ssl.CERT_REQUIRED)]
    saved, = (tmp_path / "lumi").glob("*.png")
    assert saved.read_bytes() == b"image"
    assert Path(f"{saved}:Zone.Identifier").read_text() == (
        "[ZoneTransfer]\nZoneId=3\nHostUrl=https://example.test/pic.exe\n"
    )


@pytest.mark.parametrize("mime", ["application/octet-stream", "image/svg+xml", "text/html", "application/javascript"])
def test_inert_suffix_and_no_same_second_overwrite(tmp_path, network, monkeypatch, mime):
    replies, _, _ = network
    monkeypatch.setattr(browser.time, "strftime", lambda *_: "20260101-000000")
    for data in ("first", "second"):
        replies.append(f"HTTP/1.1 200 OK\r\nContent-Type: {mime}\r\n\r\n{data}".encode())
        browser.download_urls(["http://example.test/setup.exe"], dest_root=tmp_path)
    saved = list((tmp_path / "lumi").iterdir())
    assert len(saved) == 2 and all(file.suffix == ".download" for file in saved)
    assert {file.read_text() for file in saved} == {"first", "second"}
    assert all("ZoneId=3" in Path(f"{file}:Zone.Identifier").read_text() for file in saved)


def test_exclusive_and_fail_closed_without_zone(tmp_path, monkeypatch):
    monkeypatch.setattr(browser.secrets, "token_hex", lambda _: "fixed")
    existing = tmp_path / "prefix-fixed.txt"
    existing.write_text("keep")
    with pytest.raises(FileExistsError):
        browser._save_download(tmp_path, "prefix", b"new", ".txt", "http://example.test")
    assert existing.read_text() == "keep"
    monkeypatch.setattr(Path, "write_bytes", Mock(side_effect=OSError("no ADS")))
    with pytest.raises(OSError, match="no ADS"):
        browser._save_download(tmp_path, "other", b"payload", ".txt", "http://example.test")
    assert list(tmp_path.iterdir()) == [existing]


@pytest.mark.parametrize("child", [False, True])
def test_refuse_download_junction(tmp_path, network, child):
    root, outside = tmp_path / "Lumi", tmp_path / "outside"
    outside.mkdir()
    if child:
        root.mkdir()
    _winapi.CreateJunction(str(outside), str(root / "lumi" if child else root))
    with pytest.raises(OSError, match="linked"):
        browser.download_urls(["http://example.test"], dest_root=root)
    assert not network[1] and not list(outside.iterdir())
