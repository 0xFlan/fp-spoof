"""A loopback SOCKS5 relay for authenticated upstream proxies.

Chrome can send traffic through SOCKS5, but its proxy API cannot carry a
username or password.  This relay accepts Chrome's ordinary no-auth SOCKS5
handshake on ``127.0.0.1`` and performs the authenticated RFC 1929 handshake
with the real upstream.  The browser never needs to know the credentials.

It is deliberately small and dependency-free: CONNECT over TCP only, no UDP
associate, and no listener on a non-loopback address.
"""

from __future__ import annotations

import select
import socket
import struct
import threading
from typing import Any, Dict, List, Optional, Tuple

from fpr import net

LOOPBACK = "127.0.0.1"


class SocksRelayError(RuntimeError):
    """The relay could not be built or the upstream rejected the route."""


class Socks5Relay:
    """Accept no-auth SOCKS5 clients and forward through authenticated SOCKS5."""

    def __init__(
        self,
        upstream_host: str,
        upstream_port: int,
        username: Optional[str] = None,
        password: Optional[str] = None,
        listen_host: str = LOOPBACK,
        listen_port: int = 0,
    ) -> None:
        if listen_host != LOOPBACK:
            raise SocksRelayError("the relay only listens on 127.0.0.1")
        self.upstream_host = str(upstream_host)
        self.upstream_port = int(upstream_port)
        self.username = username
        self.password = "" if password is None else str(password)
        self.listen_host = listen_host
        self.connections: List[Dict[str, Any]] = []
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind((listen_host, int(listen_port)))
        self.port = int(self._server.getsockname()[1])
        self._server.listen(32)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active: set = set()

    @classmethod
    def from_proxy(
        cls,
        proxy: Any,
        listen_host: str = LOOPBACK,
        listen_port: int = 0,
    ) -> "Socks5Relay":
        payload = net.parse(proxy)
        if not payload or payload.get("mode") != "fixed_servers":
            raise SocksRelayError("a fixed_servers SOCKS5 proxy is required")
        if payload.get("scheme") != "socks5":
            raise SocksRelayError("the relay supports SOCKS5 upstreams only")
        return cls(
            payload["host"],
            payload["port"],
            username=payload.get("username"),
            password=payload.get("password"),
            listen_host=listen_host,
            listen_port=listen_port,
        )

    @property
    def has_credentials(self) -> bool:
        return self.username is not None

    def local_proxy(self) -> Dict[str, Any]:
        """The no-auth proxy payload Chrome should apply."""
        return {
            "mode": "fixed_servers",
            "scheme": "socks5",
            "host": self.listen_host,
            "port": self.port,
            "bypass": [],
        }

    def start(self) -> "Socks5Relay":
        if self._thread is None:
            self._thread = threading.Thread(target=self._accept, daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        try:
            self._server.close()
        except OSError:
            pass
        for sock in list(self._active):
            try:
                sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def __enter__(self) -> "Socks5Relay":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    @staticmethod
    def _read(sock: socket.socket, count: int) -> bytes:
        data = b""
        while len(data) < count:
            chunk = sock.recv(count - len(data))
            if not chunk:
                raise ConnectionError("peer closed")
            data += chunk
        return data

    @staticmethod
    def _read_target(sock: socket.socket, atyp: int) -> Tuple[str, int]:
        if atyp == 1:
            host = socket.inet_ntoa(Socks5Relay._read(sock, 4))
        elif atyp == 3:
            length = Socks5Relay._read(sock, 1)[0]
            host = Socks5Relay._read(sock, length).decode("idna")
        elif atyp == 4:
            host = socket.inet_ntop(socket.AF_INET6, Socks5Relay._read(sock, 16))
        else:
            raise SocksRelayError("unsupported address type")
        port = struct.unpack("!H", Socks5Relay._read(sock, 2))[0]
        return host, port

    @staticmethod
    def _encode_target(host: str, port: int) -> Tuple[int, bytes, bytes]:
        try:
            packed = socket.inet_pton(socket.AF_INET, host)
            return 1, packed, struct.pack("!H", port)
        except OSError:
            pass
        try:
            packed = socket.inet_pton(socket.AF_INET6, host)
            return 4, packed, struct.pack("!H", port)
        except OSError:
            pass
        raw = host.encode("idna")
        if not raw or len(raw) > 255:
            raise SocksRelayError("target hostname is invalid")
        return 3, bytes([len(raw)]) + raw, struct.pack("!H", port)

    def _authenticate(self, upstream: socket.socket) -> None:
        methods = b"\x00\x02" if self.has_credentials else b"\x00"
        upstream.sendall(b"\x05" + bytes([len(methods)]) + methods)
        version, chosen = self._read(upstream, 2)
        if version != 5:
            raise SocksRelayError("upstream is not SOCKS5")
        if chosen == 0:
            return
        if chosen != 2:
            raise SocksRelayError("upstream refused all offered authentication methods")
        if not self.has_credentials:
            raise SocksRelayError("upstream requires credentials")
        user = str(self.username).encode("utf-8")
        password = self.password.encode("utf-8")
        if len(user) > 255 or len(password) > 255:
            raise SocksRelayError("SOCKS credentials are longer than 255 bytes")
        upstream.sendall(
            b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password
        )
        version, status = self._read(upstream, 2)
        if version != 1 or status != 0:
            raise SocksRelayError("upstream rejected the credentials")

    def _connect_upstream(self, host: str, port: int) -> socket.socket:
        upstream = socket.create_connection(
            (self.upstream_host, self.upstream_port), timeout=20
        )
        try:
            self._authenticate(upstream)
            atyp, address, port_bytes = self._encode_target(host, port)
            upstream.sendall(b"\x05\x01\x00" + bytes([atyp]) + address + port_bytes)
            version, reply, _reserved, reply_atyp = self._read(upstream, 4)
            if version != 5 or reply != 0:
                raise SocksRelayError("upstream could not reach the target (reply %d)" % reply)
            if reply_atyp == 1:
                self._read(upstream, 4)
            elif reply_atyp == 3:
                self._read(upstream, self._read(upstream, 1)[0])
            elif reply_atyp == 4:
                self._read(upstream, 16)
            else:
                raise SocksRelayError("upstream returned an invalid bound address")
            self._read(upstream, 2)
            return upstream
        except Exception:
            upstream.close()
            raise

    def _handle(self, client: socket.socket) -> None:
        upstream: Optional[socket.socket] = None
        self._active.add(client)
        try:
            client.settimeout(20)
            version, count = self._read(client, 2)
            methods = self._read(client, count)
            if version != 5 or 0 not in methods:
                client.sendall(b"\x05\xff")
                return
            client.sendall(b"\x05\x00")

            version, command, _reserved, atyp = self._read(client, 4)
            if version != 5:
                return
            host, port = self._read_target(client, atyp)
            entry = {
                "host": host,
                "port": port,
                "command": command,
                "upstream": "%s:%d" % (self.upstream_host, self.upstream_port),
            }
            self.connections.append(entry)
            if command != 1:
                client.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                return

            try:
                upstream = self._connect_upstream(host, port)
            except (OSError, SocksRelayError) as exc:
                entry["error"] = str(exc)
                client.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                return

            self._active.add(upstream)
            client.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            client.settimeout(None)
            upstream.settimeout(None)
            entry["connected"] = True
            self._relay(client, upstream)
        except (OSError, ConnectionError, SocksRelayError):
            pass
        finally:
            self._active.discard(client)
            if upstream is not None:
                self._active.discard(upstream)
                try:
                    upstream.close()
                except OSError:
                    pass
            try:
                client.close()
            except OSError:
                pass

    @staticmethod
    def _relay(client: socket.socket, upstream: socket.socket) -> None:
        peers = [client, upstream]
        while True:
            try:
                readable, _, _ = select.select(peers, [], [], 30)
            except (OSError, ValueError):
                return
            if not readable:
                return
            for source in readable:
                data = source.recv(65536)
                if not data:
                    return
                destination = upstream if source is client else client
                destination.sendall(data)
