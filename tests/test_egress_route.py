"""The route is measured, not believed: fetch through it and read the browser."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from fpr import egress


class _EchoProxy:
    """A forward HTTP proxy that answers every request with an IP payload."""

    def __init__(self, payload):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                return

            def do_GET(self):  # noqa: N802 - handler API
                outer.requests.append(self.requestline)
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture()
def echo():
    with _EchoProxy({"ip": "198.51.100.9", "city": "Frankfurt", "country": "DE",
                     "org": "AS9 route"}) as proxy:
        yield proxy


def test_fetch_goes_through_the_route(echo):
    persona = {"proxy": {"scheme": "http", "host": "127.0.0.1", "port": echo.port}}
    payload = egress.fetch("http://echo.test/json", proxy=persona["proxy"])
    assert payload["ip"] == "198.51.100.9"
    assert any("echo.test" in line for line in echo.requests)


def test_a_dead_route_is_an_error():
    persona = {"proxy": {"scheme": "http", "host": "127.0.0.1", "port": 1}}
    with pytest.raises(egress.EgressError):
        egress.fetch("http://echo.test/json", proxy=persona["proxy"], timeout=1.0)


def _persona(ip="203.0.113.7", proxy=True, policy="filter"):
    persona = {"geo": {"city": "Dallas", "country": "US", "timezone": "America/Chicago"}}
    if proxy:
        persona["proxy"] = {"scheme": "http", "host": "10.0.0.1", "port": 8000}
        persona["proxyMeta"] = {"ip": ip}
    persona["webrtcPolicy"] = policy
    return persona


def test_a_route_that_exits_where_it_was_verified_is_a_match():
    result = egress.compare({"ip": "203.0.113.7", "loc": "32.77,-96.79"}, _persona())
    assert result["status"] == "match"
    assert result["expected_ip"] == "203.0.113.7"


def test_a_route_that_moved_is_changed_not_a_match():
    result = egress.compare({"ip": "203.0.113.99"}, _persona())
    assert result["status"] == "changed"
    assert any("moved" in note for note in result["notes"])


def test_a_dead_route_is_reported_not_hidden():
    result = egress.compare({}, _persona(), error="connection refused")
    assert result["status"] == "dead"


def test_an_unrecorded_route_is_unverified():
    persona = _persona()
    persona.pop("proxyMeta")
    result = egress.compare({"ip": "203.0.113.7"}, persona)
    assert result["status"] == "unverified"


def test_no_route_is_direct():
    result = egress.compare({"ip": "203.0.113.7"}, _persona(proxy=False))
    assert result["status"] == "direct"
    assert any("real one" in note for note in result["notes"])


def test_candidate_parsing_marks_private_addresses():
    raw = [
        "candidate:842163049 1 udp 1677729535 192.168.1.44 51234 typ srflx raddr 0.0.0.0 rport 0",
        "candidate:1 1 udp 2113937151 203.0.113.7 62000 typ host",
        "candidate:2 1 tcp 1518280447 0.0.0.0 9 typ host tcptype active",
    ]
    parsed = egress.parse_candidates(raw)
    assert parsed[0]["private"] is True
    assert parsed[1]["private"] is False
    assert len(parsed) == 2, parsed
    assert all(item["address"] != "0.0.0.0" for item in parsed)


def test_a_private_candidate_is_a_leak():
    candidates = egress.parse_candidates([
        "candidate:1 1 udp 2113937151 192.168.1.44 62000 typ host",
        "candidate:2 1 udp 1677729535 203.0.113.7 51234 typ srflx",
    ])
    notes = egress.leaks_from_ice(candidates, "203.0.113.7")
    assert any("local network" in note for note in notes)
    assert not any("not the route exit" in note for note in notes)


def test_a_foreign_public_candidate_is_a_leak_but_filter_can_drop_it():
    candidates = egress.parse_candidates([
        "candidate:1 1 udp 1677729535 198.51.100.50 51234 typ srflx",
    ])
    assert egress.leaks_from_ice(candidates, "203.0.113.7")
    assert egress.leaks_from_ice(candidates, "203.0.113.7", guarded=False)


class _FakeCDP:
    def __init__(self, ip="203.0.113.7", candidates=None, fail=False):
        self.ip = ip
        self.candidates = candidates or []
        self.fail = fail

    def evaluate(self, expression, await_promise=False):
        if "RTCPeerConnection" in expression:
            return {"ok": True, "candidates": self.candidates}
        if self.fail:
            return {"ok": False, "error": "cross-origin"}
        return {"ok": True, "text": json.dumps({"ip": self.ip})}


def test_the_browser_audit_passes_a_clean_route():
    cdp = _FakeCDP(candidates=["candidate:2 1 udp 1677729535 203.0.113.7 51234 typ srflx"])
    result = egress.audit(cdp, _persona(), wait=0.1)
    assert result["ok"] is True
    assert result["status"] == "match"
    assert result["leaks"] == []


def test_the_browser_audit_fails_on_a_lan_candidate():
    cdp = _FakeCDP(candidates=["candidate:1 1 udp 2113937151 10.1.2.3 62000 typ host"])
    result = egress.audit(cdp, _persona(), wait=0.1)
    assert result["ok"] is False
    assert result["leaks"]


def test_the_browser_audit_falls_back_when_cors_blocks_the_first_fetch():
    cdp = _FakeCDP(ip="203.0.113.7", fail=True)
    result = egress.audit(cdp, _persona(), wait=0.1)
    assert result["status"] == "dead"
    assert result["ok"] is False
