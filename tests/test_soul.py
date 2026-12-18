"""Tests for Lumi's personal/OSS soul layer, Full Trust mode, wake-word, and browser extract/download tools."""

import io
import socket

import pytest
from PIL import Image

from lumi import browser, codex, instant, pilot, soul
from lumi.workspace import View


def test_soul_reads_personal_files_with_fallback(tmp_path, monkeypatch):
    personal = tmp_path / "personal"
    appdata = tmp_path / "appdata"
    monkeypatch.setattr(soul, "_candidates", lambda: (personal, appdata))
    assert soul.block() == ""

    appdata.mkdir()
    (appdata / "SOUL.md").write_text("Be direct and fun.", encoding="utf-8")
    assert "Be direct and fun." in soul.block()

    personal.mkdir()
    (personal / "SOUL.md").write_text("Personal Lumi soul.", encoding="utf-8")
    (personal / "USER.md").write_text("Build profitable products.", encoding="utf-8")
    combined = soul.block()
    assert "Personal Lumi soul." in combined
    assert "Build profitable products." in combined
    assert "Be direct and fun." not in combined


def test_full_trust_still_requires_confirmation():
    with pytest.raises(ValueError, match="off limits"):
        pilot.parse_line({"do": "open", "app": "PowerShell"}, (1000, 600))
    assert pilot.review_reason(pilot.Action("click", risk="confirm"), "Send") != ""

    with pytest.raises(ValueError, match="off limits"):
        pilot.parse_line({"do": "open", "app": "PowerShell"}, (1000, 600), full_trust=True)
    assert pilot.review_reason(pilot.Action("click", risk="confirm"), "Send", full_trust=True) != ""
    assert pilot.review_reason(pilot.Action("click"), "Windows Terminal", full_trust=True) == ""
    assert pilot.review_reason(pilot.Action("click"), "Pay now", full_trust=True) != ""


def test_instant_accepts_lumi_wake_word():
    view = View(Image.new("RGB", (960, 540)), (0, 0, 960, 540), 0, "x", {}, {})
    res = instant.match("Hey Lumi, scroll down", view, find=lambda _: None)
    assert res is not None and res[1]["do"] == "scroll"


def test_browser_extract_images_links_and_text(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("93.184.216.34", 443))])

    class StubBrowser:
        def __init__(self):
            self.calls = []

        def call(self, method, **params):
            self.calls.append((method, params))
            if method == "Page.getFrameTree":
                return {"frameTree": {"frame": {"id": "a", "url": "https://pinterest.com"}}}
            if method == "Page.createIsolatedWorld":
                return {"executionContextId": 1}
            expr = params.get("expression", "")
            if "querySelectorAll('img')" in expr:
                return {"result": {"value": [{"alt": "Thread art", "w": 736, "h": 920, "url": "https://i.pinimg.com/736x/a.jpg"}]}}
            if "querySelectorAll('a[href]')" in expr:
                return {"result": {"value": [{"text": "Open thread", "url": "https://example.com/1"}]}}
            return {"result": {"value": {"title": "Pinterest", "url": "https://pinterest.com", "text": "Saved pins"}}}

    desk = browser.BrowserDesk(browser=StubBrowser())
    imgs = desk.extract("images", 14)
    assert "Thread art" in imgs and "https://i.pinimg.com/736x/a.jpg" in imgs
    links = desk.extract("links", 10)
    assert "Open thread" in links and "https://example.com/1" in links
    text = desk.extract("text", 1000)
    assert "Pinterest" in text and "Saved pins" in text


def test_download_urls_blocks_private_hosts_and_saves_public(tmp_path, monkeypatch):
    monkeypatch.setattr(
        browser.socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1" if host == "localhost" else "93.184.216.34", port))],
    )
    with pytest.raises(RuntimeError, match="Download failed"):
        browser.download_urls(["http://localhost:8080/secret.txt"], folder="test", dest_root=tmp_path)

    class FakeResp(io.BytesIO):
        def __init__(self, url, data):
            super().__init__(data)
            self._url = url
            self.headers = {"Content-Type": "image/jpeg"}

        def geturl(self):
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(browser.urllib.request, "urlopen", lambda req, timeout=15: FakeResp(req.full_url, b"\xff\xd8\xffdemo"))
    receipt = browser.download_urls(
        ["https://example.com/pin1.jpg", "https://example.com/pin2.jpg"],
        folder="../Pinterest Pins!",
        dest_root=tmp_path,
    )
    assert "Downloaded 2 of 2 files" in receipt
    saved = list((tmp_path / "pinterest-pins").glob("*.jpg"))
    assert len(saved) == 2


def test_token_efficiency_defaults_and_chat_only():
    assert codex.REFRESH_TURNS <= 8
    assert pilot.CHAT_ONLY.fullmatch("Sorry.")
    assert pilot.CHAT_ONLY.fullmatch("Where'd you go?")
    assert not pilot.CHAT_ONLY.fullmatch("Download the top 14 pins")
