"""The loopback relay authenticates upstream without exposing credentials to Chrome."""

from __future__ import annotations

import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fpr.socks import Socks5Relay
from tools.socks5_listener import Socks5Listener


class Origin:
    def __init__(self) -> None:
        outer = self
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                return

            def do_GET(self):  # noqa: N802
                outer.requests.append(self.path)
                body = b"relay-ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _connect(relay: Socks5Relay, host: str, port: int) -> socket.socket:
    client = socket.create_connection(("127.0.0.1", relay.port), timeout=5)
    client.sendall(b"\x05\x01\x00")
    assert client.recv(2) == b"\x05\x00"
    raw = host.encode("idna")
    client.sendall(
        b"\x05\x01\x00\x03" + bytes([len(raw)]) + raw + struct.pack("!H", port)
    )
    return client


def test_authenticated_relay_carries_the_page_and_keeps_credentials_upstream():
    origin = Origin()
    with Socks5Listener(
        ("127.0.0.1", origin.port), username="alice", password="s3cret"
    ) as upstream:
        with Socks5Relay(
            "127.0.0.1", upstream.port, username="alice", password="s3cret"
        ).start() as relay:
            client = _connect(relay, "relay.fpspoof.test", origin.port)
            try:
                assert client.recv(10) == b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00"
                client.sendall(
                    b"GET / HTTP/1.1\r\nHost: relay.fpspoof.test\r\n"
                    b"Connection: close\r\n\r\n"
                )
                body = b""
                while b"relay-ok" not in body:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    body += chunk
                assert b"relay-ok" in body, body
            finally:
                client.close()
            assert relay.connections and relay.connections[0]["connected"]
            assert relay.connections[0]["host"] == "relay.fpspoof.test"
        assert upstream.connections
        assert upstream.connections[0]["auth"] == {"username": "alice", "ok": True}
    assert origin.requests == ["/"]
    origin.close()


def test_bad_upstream_credentials_fail_without_reaching_the_target():
    origin = Origin()
    with Socks5Listener(
        ("127.0.0.1", origin.port), username="alice", password="s3cret"
    ) as upstream:
        with Socks5Relay(
            "127.0.0.1", upstream.port, username="alice", password="wrong"
        ).start() as relay:
            client = _connect(relay, "relay.fpspoof.test", origin.port)
            try:
                reply = client.recv(10)
            finally:
                client.close()
            assert reply[1] == 5
            assert relay.connections and "error" in relay.connections[0]
        assert upstream.connections == []
    assert origin.requests == []
    origin.close()
