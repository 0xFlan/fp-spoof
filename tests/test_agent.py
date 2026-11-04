"""The agent fetch layer obeys robots, spacing, retries and refusals."""

from __future__ import annotations

import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from fpr.agent import DEFAULT_AGENT, AgentError, Fetcher, RobotsRules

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
