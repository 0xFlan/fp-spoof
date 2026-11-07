"""WebSocket client for Chrome's loopback DevTools endpoint.

The launcher talks to a browser it started over ``--remote-debugging-pipe``,
which needs no socket at all.  A *browsing session* outlives the command that
started it, so every later command has to attach to a browser it did not spawn.
That means Chrome's loopback WebSocket endpoint, and the standard library has
no client for it.  This module is the client: handshake, masked frames,
ping/pong, and the CDP request/reply loop on top -- nothing in between us and
the protocol.

``Runtime.enable`` is never called.  The console-preview side effect that once
made it a giveaway was removed in V8 in May 2025, so it is no longer the tell
it was -- but a page can still watch the command arrive, and
``Runtime.evaluate`` works without it.  What a page can still observe is
per-command (an injected ``//# sourceURL``, a ``Runtime.addBinding`` global,
document interception), not per-transport.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import socket
import struct
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketError(RuntimeError):
    """Raised when the socket cannot be opened or a frame is malformed."""


# --------------------------------------------------------------------------
# frames
# --------------------------------------------------------------------------

def encode_frame(payload: bytes, opcode: int = 0x1, mask: bool = True) -> bytes:
    """One frame. A client must mask, and Chrome rejects an unmasked one."""
    length = len(payload)
    header = bytearray([0x80 | opcode])
    mask_bit = 0x80 if mask else 0
    if length < 126:
        header.append(mask_bit | length)
    elif length < (1 << 16):
        header.append(mask_bit | 126)
        header += struct.pack("!H", length)
    else:
        header.append(mask_bit | 127)
        header += struct.pack("!Q", length)
    if not mask:
        return bytes(header) + payload
    key = os.urandom(4)
    header += key
    masked = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return bytes(header) + masked


def decode_frame(data: bytes) -> Tuple[Dict[str, Any], int]:
    """Parse one frame; return ``(frame, bytes_consumed)``.

    Raises ``WebSocketError("short frame")`` while ``data`` is still incomplete,
    which is the caller's signal to read more bytes and try again.
    """
    if len(data) < 2:
        raise WebSocketError("short frame")
    first, second = data[0], data[1]
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    offset = 2
    if length == 126:
        if len(data) < 4:
            raise WebSocketError("short frame")
        length = struct.unpack("!H", data[2:4])[0]
        offset = 4
    elif length == 127:
        if len(data) < 10:
            raise WebSocketError("short frame")
        length = struct.unpack("!Q", data[2:10])[0]
        offset = 10
    key = b""
    if masked:
        if len(data) < offset + 4:
            raise WebSocketError("short frame")
        key = data[offset:offset + 4]
        offset += 4
    if len(data) < offset + length:
        raise WebSocketError("short frame")
    payload = data[offset:offset + length]
    if masked:
        payload = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))
    return {"fin": bool(first & 0x80), "opcode": opcode, "payload": payload}, offset + length


# --------------------------------------------------------------------------
# socket
# --------------------------------------------------------------------------

class WebSocket:
    """A connected client socket. Text frames in, text frames out."""

    def __init__(self, sock: socket.socket, buffer: bytes = b"") -> None:
        self._sock = sock
        self._buffer = buffer

    @classmethod
    def connect(cls, url: str, timeout: float = 30.0) -> "WebSocket":
        parts = urlsplit(url)
        if parts.scheme not in ("ws", "wss"):
            raise WebSocketError("not a websocket url: %s" % url)
        host = parts.hostname or "127.0.0.1"
        port = parts.port or (443 if parts.scheme == "wss" else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            "GET %s HTTP/1.1\r\n"
            "Host: %s:%d\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key)
        )
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise WebSocketError("cannot reach %s:%d: %s" % (host, port, exc)) from exc
        try:
            sock.sendall(request.encode("ascii"))
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    raise WebSocketError("the endpoint closed during the handshake")
                data += chunk
        except OSError as exc:
            sock.close()
            raise WebSocketError("handshake failed: %s" % exc) from exc
        head, _, rest = data.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if "101" not in status:
            sock.close()
            raise WebSocketError("the endpoint refused the upgrade: %s" % status)
        expected = base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest())
        if expected.lower() not in head.lower():
            sock.close()
            raise WebSocketError("the endpoint returned the wrong accept key")
        return cls(sock, rest)

    # -- transport ---------------------------------------------------------

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        try:
            self._sock.sendall(encode_frame(payload, opcode=opcode))
        except OSError as exc:
            raise WebSocketError("cannot write to the browser: %s" % exc) from exc

    def _read_frame(self, timeout: float) -> Dict[str, Any]:
        deadline = time.time() + timeout
        while True:
            try:
                frame, used = decode_frame(self._buffer)
            except WebSocketError:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise WebSocketError("timed out waiting for the browser")
                try:
                    self._sock.settimeout(remaining)
                    chunk = self._sock.recv(1 << 16)
                except socket.timeout as exc:
                    raise WebSocketError("timed out waiting for the browser") from exc
                except OSError as exc:
                    raise WebSocketError("the browser connection failed: %s" % exc) from exc
                if not chunk:
                    raise WebSocketError("the browser closed the connection")
                self._buffer += chunk
                continue
            self._buffer = self._buffer[used:]
            return frame

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self, timeout: float = 30.0) -> Optional[str]:
        """Next text message, or ``None`` when the browser closed the socket."""
        chunks = []
        while True:
            frame = self._read_frame(timeout)
            opcode = frame["opcode"]
            if opcode == 0x8:
                return None
            if opcode == 0x9:
                self._send_frame(0xA, frame["payload"])
                continue
            if opcode == 0xA:
                continue
            if opcode not in (0x0, 0x1):
                continue
            chunks.append(frame["payload"])
            if frame["fin"]:
                return b"".join(chunks).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"\x03\xe8")
        except WebSocketError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass


# --------------------------------------------------------------------------
# http endpoints
# --------------------------------------------------------------------------

def http_json(port: int, path: str = "/json/list", timeout: float = 5.0) -> Any:
    """Read one of Chrome's loopback JSON endpoints."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path, headers={"Host": "127.0.0.1:%d" % port})
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            raise WebSocketError("GET %s returned %d" % (path, response.status))
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError as exc:
            raise WebSocketError("GET %s did not return JSON" % path) from exc
    except OSError as exc:
        raise WebSocketError("cannot reach the browser on port %d: %s" % (port, exc)) from exc
    finally:
        connection.close()


class SocketCDP:
    """CDP over a loopback WebSocket.

    Same ``call``/``evaluate`` shape as :class:`launcher.cdp.PipeCDP`, so a
    browsing session and a launcher session can share the persona calls.
    """

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self._next_id = 0
        self._events: List[Dict[str, Any]] = []

    @classmethod
    def connect(cls, url: str, timeout: float = 30.0) -> "SocketCDP":
        return cls(WebSocket.connect(url, timeout=timeout))

    def call(self, method: str, params: Optional[Dict[str, Any]] = None,
             timeout: float = 30.0,
             session_id: Optional[str] = None) -> Dict[str, Any]:
        self._next_id += 1
        message_id = self._next_id
        payload: Dict[str, Any] = {"id": message_id, "method": method, "params": params or {}}
        if session_id:
            payload["sessionId"] = session_id
        self.ws.send_text(json.dumps(payload))
        deadline = time.time() + timeout
        while True:
            for index, event in enumerate(self._events):
                if event.get("id") != message_id:
                    continue
                self._events.pop(index)
                if "error" in event:
                    error = event["error"]
                    raise WebSocketError("%s failed: %s" % (method, error.get("message", error)))
                return event.get("result", {})
            remaining = deadline - time.time()
            if remaining <= 0:
                raise WebSocketError("%s timed out" % method)
            text = self.ws.recv_text(timeout=remaining)
            if text is None:
                raise WebSocketError("%s: the browser closed the connection" % method)
            try:
                message = json.loads(text)
            except ValueError as exc:
                raise WebSocketError("malformed CDP frame: %s" % exc) from exc
            if message.get("id") != message_id:
                # A worker target attaches as a reply to no call of ours;
                # keeping the event is what lets `poll` resume it, and the
                # listener resumes it before the reply this call is waiting for.
                self._stash(message)
                continue
            if "error" in message:
                error = message["error"]
                raise WebSocketError("%s failed: %s" % (method, error.get("message", error)))
            return message.get("result", {})

    def _stash(self, message: Dict[str, Any]) -> None:
        self._events.append(message)
        listener = getattr(self, "listener", None)
        if listener is None:
            return
        try:
            listener(message)
        except Exception:  # a listener must never break the transport
            pass

    def poll(self, timeout: float = 0.2) -> Optional[Dict[str, Any]]:
        """Next message from the browser, or ``None`` after ``timeout``."""
        if self._events:
            return self._events.pop(0)
        try:
            text = self.ws.recv_text(timeout=timeout)
        except WebSocketError as exc:
            if "timed out" in str(exc):
                return None
            raise
        if text is None:
            raise WebSocketError("the browser closed the connection")
        try:
            return json.loads(text)
        except ValueError as exc:
            raise WebSocketError("malformed CDP frame: %s" % exc) from exc

    def evaluate(self, expression: str, timeout: float = 30.0, await_promise: bool = True) -> Any:
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": await_promise},
            timeout=timeout,
        )
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            description = (details.get("exception") or {}).get("description")
            raise WebSocketError("page exception: %s" % (description or details.get("text")))
        return result.get("result", {}).get("value")

    def close(self) -> None:
        self.ws.close()
