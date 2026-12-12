"""The agent fetch layer obeys robots, spacing, retries and refusals."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from fpr.agent import (
    DEFAULT_AGENT,
    AgentError,
    Fetcher,
    RobotsRules,
    accept_language,
    browser_headers,
    looks_blocked,
)
from fpr import net, proxypool
from fpr.fingerprint import gen
from launcher.launch import chrome_path
from models import store
from tools.socks5_listener import Socks5Listener

REPO = Path(__file__).resolve().parents[1]


class _Handler(BaseHTTPRequestHandler):
    routes = {}
    hits = []

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        type(self).hits.append((self.path, dict(self.headers)))
        route = type(self).routes.get(self.path)
        if route is None:
            route = {"status": 404, "body": b"not found"}
        if callable(route):
            route = route(self)
        status = route.get("status", 200)
        body = route.get("body", b"")
        if not isinstance(body, bytes):
            body = body.encode("utf-8")
        self.send_response(status)
        for key, value in (route.get("headers") or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Type", route.get("content_type", "text/html"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if status != 304:
            self.wfile.write(body)

    def log_message(self, *args):  # keep pytest output clean
        pass


@pytest.fixture()
def site():
    handler = type("Handler", (_Handler,), {"routes": {}, "hits": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:%d" % server.server_address[1]
    try:
        yield base, handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _fetcher(**kwargs):
    waits = []
    kwargs.setdefault("delay", 0.0)
    kwargs.setdefault("respect_robots", True)
    fetcher = Fetcher(sleep=waits.append, **kwargs)
    return fetcher, waits


def test_robots_disallow_stops_before_the_request(site):
    base, handler = site
    handler.routes["/robots.txt"] = {
        "content_type": "text/plain",
        "body": "User-agent: Facet-Agent\nDisallow: /members-only\nAllow: /\n",
    }
    fetcher, _ = _fetcher_respect()
    result = fetcher.fetch(base + "/members-only/report")
    assert result["ok"] is False
    assert result["status"] == "robots-disallowed"
    assert [hit[0] for hit in handler.hits] == ["/robots.txt"]


def _fetcher_respect():
    return _fetcher()


def test_robots_rules_use_the_longest_match():
    rules = RobotsRules.from_text(
        "User-agent: *\nDisallow: /a\nAllow: /a/b\nDisallow: /a/b/c\n")
    assert rules.allows("/a/x", "Facet-Agent") is False
    assert rules.allows("/a/b/x", "Facet-Agent") is True
    assert rules.allows("/a/b/c/x", "Facet-Agent") is False
    assert rules.allows("/z", "Facet-Agent") is True


def test_crawl_delay_is_the_spacing_floor(site):
    base, handler = site
    handler.routes["/robots.txt"] = {
        "content_type": "text/plain",
        "body": "User-agent: *\nCrawl-delay: 4\n",
    }
    handler.routes["/one"] = {"body": "one"}
    handler.routes["/two"] = {"body": "two"}
    fetcher, waits = _fetcher(delay=0.0)
    assert fetcher.fetch(base + "/one")["ok"] is True
    assert fetcher.fetch(base + "/two")["ok"] is True
    assert waits and waits[0] == pytest.approx(4.0, abs=0.5)


def test_etag_revalidation_reuses_the_cached_body(site):
    base, handler = site
    calls = {"n": 0}

    def not_modified(request):
        calls["n"] += 1
        if request.headers.get("If-None-Match") == '"v1"':
            return {"status": 304, "headers": {"ETag": '"v1"'}}
        return {"status": 200, "body": b"<html>stable</html>",
                "headers": {"ETag": '"v1"'}}

    handler.routes["/page"] = not_modified
    fetcher, _ = _fetcher(delay=0.0)
    first = fetcher.fetch(base + "/page")
    second = fetcher.fetch(base + "/page")
    assert first["ok"] and first["from_cache"] is False
    assert second["ok"] and second["revalidated"] is True
    assert second["from_cache"] is True
    assert second["body"] == b"<html>stable</html>"
    assert calls["n"] == 2


def test_retry_after_is_honoured_then_reported(site):
    base, handler = site
    attempts = {"n": 0}

    def limited(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return {"status": 429, "headers": {"Retry-After": "2"}, "body": b"slow down"}
        return {"status": 200, "body": b"ok now"}

    handler.routes["/api"] = limited
    fetcher, waits = _fetcher(delay=0.0)
    result = fetcher.fetch(base + "/api")
    assert result["ok"] is True
    assert result["attempts"] == 2
    assert 2.0 in [round(w, 3) for w in waits]


def test_a_challenge_page_is_reported_not_solved(site):
    base, handler = site
    handler.routes["/blocked"] = {
        "status": 403,
        "body": b"<html><title>Access denied</title>complete the CAPTCHA</html>",
    }
    fetcher, _ = _fetcher(delay=0.0)
    result = fetcher.fetch(base + "/blocked")
    assert result["ok"] is False
    assert result["blocked"] is True
    assert result["attempts"] == 1
    assert "refused" in " ".join(result["notes"]).lower()


def test_a_challenge_served_with_200_is_still_a_block(site):
    base, handler = site
    handler.routes["/challenge"] = {
        "status": 200,
        "body": b"<html>Checking your browser before accessing</html>",
    }
    fetcher, _ = _fetcher(delay=0.0)
    result = fetcher.fetch(base + "/challenge")
    assert result["blocked"] is True
    assert result["ok"] is False


def test_the_client_identifies_itself(site):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    fetcher, _ = _fetcher(delay=0.0)
    fetcher.fetch(base + "/hello")
    headers = [hit[1] for hit in handler.hits if hit[0] == "/hello"][0]
    assert headers["User-Agent"].startswith("Facet-Agent/")


def test_a_none_identity_falls_back_to_the_default_identifier():
    assert Fetcher(user_agent=None).user_agent == DEFAULT_AGENT


def test_the_cli_sends_the_default_identity(site):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "agent", "--no-cache", "--delay", "0",
         base + "/hello"],
        cwd=str(REPO), capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    headers = [hit[1] for hit in handler.hits if hit[0] == "/hello"][0]
    assert headers["User-Agent"].startswith("Facet-Agent/")


def test_non_http_urls_are_refused_without_a_request():
    fetcher, _ = _fetcher(delay=0.0)
    with pytest.raises(AgentError):
        fetcher.fetch("file:///etc/passwd")
    with pytest.raises(AgentError):
        fetcher.fetch("not-a-url")


# --------------------------------------------------------------------------
# persona-shaped requests
# --------------------------------------------------------------------------

class _ProxyRecorder(BaseHTTPRequestHandler):
    """An HTTP proxy that records the absolute URL it was asked to fetch."""

    seen = []

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        type(self).seen.append({"line": self.requestline,
                                "ua": self.headers.get("User-Agent")})
        body = b"<html>through the proxy</html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def proxy_site():
    handler = type("Proxy", (_ProxyRecorder,), {"seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_accept_language_descends_like_chrome():
    assert accept_language(["de-DE", "de", "en"]) == "de-DE,de;q=0.9,en;q=0.8"
    assert accept_language([]) == "en-US,en;q=0.9"


def test_persona_headers_describe_the_persona():
    persona = gen(random.Random(7), "chrome", "windows")
    headers = browser_headers(persona)
    assert headers["User-Agent"] == persona["ua"]
    assert headers["Accept-Language"].startswith(persona["languagesZ"][0])
    assert headers["sec-ch-ua"].startswith('"')
    assert "Chromium" in headers["sec-ch-ua"]
    assert headers["sec-ch-ua-platform"] == '"Windows"'
    assert headers["sec-ch-ua-mobile"] == "?0"
    # Chrome sends no client hints over plain HTTP.
    assert "sec-ch-ua" not in browser_headers(persona, secure=False)


def test_a_safari_persona_sends_no_client_hints():
    persona = gen(random.Random(7), "safari", "mac")
    assert "sec-ch-ua" not in browser_headers(persona)


def test_persona_mode_puts_the_persona_on_the_wire(site):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    persona = gen(random.Random(11), "chrome", "windows")
    fetcher, _ = _fetcher(delay=0.0, persona=persona)
    result = fetcher.fetch(base + "/hello")
    assert result["ok"] is True
    headers = [hit[1] for hit in handler.hits if hit[0] == "/hello"][0]
    assert headers["User-Agent"] == persona["ua"]
    assert headers["Accept-Language"].startswith(persona["languagesZ"][0])
    # 127.0.0.1 is plain HTTP, so a browser sends no client hints here either.
    assert headers.get("sec-ch-ua") is None
    assert result["identity"]["persona"] == persona.get("name")


def test_a_persona_proxy_carries_the_request(proxy_site, site):
    proxy_port, recorder = proxy_site
    base, origin = site
    persona = gen(random.Random(13), "chrome", "windows")
    persona["proxy"] = {"mode": "fixed_servers", "scheme": "http",
                        "host": "127.0.0.1", "port": proxy_port}
    fetcher, _ = _fetcher(delay=0.0, persona=persona)
    result = fetcher.fetch(base + "/through-the-proxy")
    assert result["ok"] is True
    assert result["identity"]["proxy"].startswith("http://127.0.0.1:")
    assert recorder.seen, "the proxy received nothing"
    assert recorder.seen[-1]["line"].startswith("GET http://")
    assert "/through-the-proxy" in recorder.seen[-1]["line"]
    assert recorder.seen[-1]["ua"] == persona["ua"]
    # The origin itself was never contacted: the route really moved.
    assert [hit[0] for hit in origin.hits] == []


def test_a_socks5_persona_reaches_the_origin(site):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    parts = urlsplit(base)
    persona = gen(random.Random(23), "chrome", "windows")
    with Socks5Listener((parts.hostname, parts.port)) as listener:
        persona["proxy"] = {"mode": "fixed_servers", "scheme": "socks5",
                            "host": "127.0.0.1", "port": listener.port}
        fetcher, _ = _fetcher(delay=0.0, persona=persona)
        result = fetcher.fetch(base + "/hello")
    assert result["ok"] is True, result["reason"]
    assert result["text"] == "hi"
    assert [entry["host"] for entry in listener.connections] == ["127.0.0.1"] * len(listener.connections)
    headers = [hit[1] for hit in handler.hits if hit[0] == "/hello"][0]
    assert headers["User-Agent"] == persona["ua"]


def test_a_socks5_persona_authenticates_upstream(site):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    parts = urlsplit(base)
    persona = gen(random.Random(29), "chrome", "windows")
    with Socks5Listener((parts.hostname, parts.port), username="alice",
                        password="s3cret") as listener:
        persona["proxy"] = {"mode": "fixed_servers", "scheme": "socks5",
                            "host": "127.0.0.1", "port": listener.port,
                            "username": "alice", "password": "s3cret"}
        fetcher, _ = _fetcher(delay=0.0, persona=persona)
        result = fetcher.fetch(base + "/hello")
    assert result["ok"] is True, result["reason"]
    assert any(entry["auth"] and entry["auth"]["ok"] for entry in listener.connections)


def test_a_refused_socks_route_is_reported_not_retried(site):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    parts = urlsplit(base)
    persona = gen(random.Random(31), "chrome", "windows")
    with Socks5Listener((parts.hostname, parts.port), username="alice",
                        password="s3cret") as listener:
        persona["proxy"] = {"mode": "fixed_servers", "scheme": "socks5",
                            "host": "127.0.0.1", "port": listener.port}
        fetcher, _ = _fetcher(delay=0.0, persona=persona)
        result = fetcher.fetch(base + "/hello")
    assert result["ok"] is False
    assert result["attempts"] == 1
    assert "proxy error" in result["reason"]


def test_the_cli_sends_a_stored_persona(tmp_path, site, monkeypatch):
    base, handler = site
    handler.routes["/hello"] = {"body": "hi"}
    persona = gen(random.Random(37), "edge", "linux")
    home = tmp_path / "home"
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(home))
    store.upsert(name="persona-under-test", browser="edge", platform="linux",
                 persona=persona)
    store.close()

    env = dict(os.environ, FPSPOOF_HOME=str(home))
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "agent", "--persona", "persona-under-test",
         "--no-cache", "--delay", "0", base + "/hello"],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    headers = [hit[1] for hit in handler.hits if hit[0] == "/hello"][0]
    assert headers["User-Agent"] == persona["ua"]


def test_an_unknown_persona_is_reported(tmp_path):
    env = dict(os.environ, FPSPOOF_HOME=str(tmp_path / "home"))
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "agent", "--persona", "nope",
         "--no-cache", "http://127.0.0.1:1/"],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 1
    assert "no profile named" in result.stderr


def test_render_refuses_to_start_without_a_persona():
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "agent", "--render", "--no-cache",
         "https://example.com/"],
        cwd=str(REPO), capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 2
    assert "persona" in result.stderr.lower()


def test_looks_blocked_is_public_and_quiet_on_a_normal_page():
    assert looks_blocked("<html>Checking your browser before accessing</html>") is True
    assert looks_blocked("<html><body>an ordinary article</body></html>") is False


@pytest.mark.skipif(chrome_path() is None, reason="no Chromium-family browser installed")
def test_render_goes_through_the_persona_proxy(tmp_path, proxy_site, monkeypatch):
    """`--render` must keep the persona's route, not just its headers."""
    proxy_port, recorder = proxy_site
    persona = gen(random.Random(43), "chrome", "windows")
    home = tmp_path / "home"
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(home))
    store.upsert(name="render-proxy", browser="chrome", platform="windows",
                 persona=persona)
    store.close()

    env = dict(os.environ, FPSPOOF_HOME=str(home))
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "agent", "--render",
         "--persona", "render-proxy",
         "--proxy", "http://127.0.0.1:%d" % proxy_port,
         "--ignore-robots", "--json", "http://render.fpspoof.test/index.html"],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    documents = [entry for entry in recorder.seen
                 if "render.fpspoof.test" in entry["line"]]
    assert documents, "the rendered navigation never reached the proxy: %r" % (recorder.seen,)
    assert documents[0]["line"].startswith("GET http://")
    assert documents[0]["ua"] == persona["ua"]


def test_render_evade_moves_a_403_to_the_next_free_route(tmp_path, monkeypatch):
    import argparse

    from api import cli

    old, new = "http://10.7.0.1:8001", "http://10.7.0.2:8002"
    persona = gen(random.Random(51), "chrome", "windows")
    persona.update({"name": "mover", "proxy": net.parse(old), "proxyUrl": old})
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    store.close()
    store.upsert("mover", browser="chrome", platform="windows", persona=persona)

    proxy = net.parse(old)
    blocked = {"html": "<title>Forbidden</title><p>Access denied</p>", "status": 403,
               "title": "Forbidden", "url": "https://shop.example/"}
    clear = {"html": "<title>Shop</title><p>goods</p>", "status": 200,
             "title": "Shop", "url": "https://shop.example/"}
    seen = []

    def render(persona, url, **kw):
        seen.append(str(kw.get("proxy")))
        return blocked if len(seen) == 1 else clear

    monkeypatch.setattr("launcher.launch.render", render)
    cooled = []
    monkeypatch.setattr(proxypool, "cool", lambda host, url: cooled.append((host, url)))
    monkeypatch.setattr(proxypool, "cooled", lambda host: [])
    monkeypatch.setattr(proxypool, "take", lambda person, avoid=(): {
        "url": new, "proxy": net.parse(new), "display": new, "meta": {}})

    args = argparse.Namespace(urls=["https://shop.example/"], headful=False, chrome=None,
                              wait=0.0, timeout=5.0, evade=True, json=True)
    report = []
    fetcher = argparse.Namespace(respect_robots=False)
    status = cli._agent_render(args, fetcher, persona, proxy, None, report)

    assert status == 0
    assert report[0]["attempts"] == 2
    assert report[0]["routes"] == [old + " -> " + new]
    assert cooled == [("shop.example", old)]
    assert seen[0] != seen[1]
    store.close()
