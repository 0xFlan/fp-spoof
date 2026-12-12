"""`browse stream`: media discovery and playback through the session route."""

import pytest

from fpr import net
from launcher import browse
from models import store

URL = "http://10.9.0.1:8001"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FPSPOOF_DB", raising=False)
    store.init_db()
    yield tmp_path / "home"
    store.close()


class FakeCDP:
    def __init__(self, events, named):
        self.events = events
        self.named = named
        self.listener = None
        self.closed = False

    def call(self, method, params=None, timeout=30.0, session_id=None):
        if method == "Page.reload":
            for event in self.events:
                if self.listener:
                    self.listener(event)
        return {}

    def poll(self, timeout=0.2):
        return None

    def evaluate(self, expression, timeout=30.0, await_promise=True):
        return self.named

    def close(self):
        self.closed = True


def _persona():
    persona = {"name": "watcher", "ua": "persona-ua", "geo": {"country": "US"},
               "proxy": net.parse(URL), "proxyUrl": URL}
    store.upsert("watcher", browser="chrome", platform="mac", persona=persona)


def _response(url, mime="application/vnd.apple.mpegurl"):
    return {"method": "Network.responseReceived",
            "params": {"response": {"url": url, "mimeType": mime}}}


@pytest.fixture()
def wired(monkeypatch):
    events = [
        _response("https://cdn.example/live/master.m3u8"),
        _response("https://cdn.example/ad.mp4", "video/mp4"),
        _response("https://cdn.example/logo.png", "image/png"),
        _response("https://jalbum.example/render.m3u8", "text/html"),
    ]
    named = ["blob:https://site.example/123", "https://site.example/poster.mp4"]
    cdp = FakeCDP(events, named)
    monkeypatch.setattr(browse, "load_state", lambda name: {"persona": "watcher"})
    monkeypatch.setattr(browse, "_connect", lambda name: (cdp, {"persona": "watcher"}))
    monkeypatch.setattr(browse, "_view", lambda c: {"url": "https://site.example/live",
                                                    "status": 200, "title": "Live"})
    return cdp


def test_media_url_accepts_playlists_and_video_but_not_assets_or_blobs():
    assert browse._media_url("https://x/a.m3u8")
    assert browse._media_url("https://x/a.mpd?token=1")
    assert browse._media_url("https://x/a", "video/mp4")
    assert not browse._media_url("https://x/a.png", "image/png")
    assert not browse._media_url("blob:https://x/1", "video/mp4")


def test_stream_collects_playlists_from_network_and_the_page(wired):
    result = browse.stream("tv", seconds=1)

    urls = [item["url"] for item in result["streams"]]
    assert urls == ["https://cdn.example/live/master.m3u8",
                    "https://cdn.example/ad.mp4",
                    # A playlist-looking path counts even when the mime lies.
                    "https://jalbum.example/render.m3u8",
                    "https://site.example/poster.mp4"]
    assert result["ok"] is True and result["blocked"] is None


def test_stream_play_uses_the_session_route_and_referer(home, wired, monkeypatch):
    _persona()
    launched = {}

    class Process:
        pid = 4242

    def popen(command, **kw):
        launched["command"] = command
        return Process()

    monkeypatch.setattr(browse, "_player_binary", lambda explicit=None: "/opt/homebrew/bin/ffplay")
    monkeypatch.setattr(browse.subprocess, "Popen", popen)

    result = browse.stream("tv", seconds=1, play=True)

    command = launched["command"]
    assert "https://cdn.example/live/master.m3u8" == command[-1]
    assert "-http_proxy" in command and URL in command
    assert "Referer: https://site.example/live" in " ".join(command)
    assert result["player"]["pid"] == 4242
    assert result["player"]["route"] == URL
