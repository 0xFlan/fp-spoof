"""Optional local TLS bridge for the launcher.

A browser extension cannot reorder a TLS ClientHello.  This module starts the
MIT-licensed ``ja3proxy`` (uTLS) on loopback, terminates TLS locally, and makes
the upstream connection with the selected browser's uTLS profile.  Chrome only
trusts the bridge's generated leaf certificate, identified by its SPKI hash, so
certificate errors stay scoped to this local bridge instead of being disabled
globally.

The bridge is deliberately opt-in.  It sees decrypted traffic, and the
upstream certificate check in ja3proxy is relaxed; use it only on systems you
own or have permission to test.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fpr import net
from fpr.socks import Socks5Relay, SocksRelayError


class TlsBridgeError(RuntimeError):
    """The optional local TLS bridge could not be started."""


def fingerprint_for(persona: Dict[str, Any]) -> str:
    """The closest uTLS profile for a persona's browser.

    uTLS profiles track browser families, not every Chrome point release.  A
    Chrome/Edge persona uses the Chrome profile, Safari uses Safari, and an iOS
    persona uses the iOS profile.  The exact profile is printed by ``fps
    launch --tls`` so a user can override it when a newer preset is available.
    """
    browser = str(persona.get("browser") or "").lower()
    platform = str(persona.get("platform") or "").lower()
    if browser == "safari":
        return "ios@14" if platform == "ios" else "safari@16.0"
    if browser in ("chrome", "edge"):
        return "chrome@131"
    return "chrome@131"


def find_ja3proxy() -> Optional[str]:
    override = os.environ.get("FPSPOOF_JA3PROXY")
    if override:
        return override if Path(override).exists() else None
    found = shutil.which("ja3proxy")
    if found:
        return found
    for candidate in (
        Path.home() / "go" / "bin" / "ja3proxy",
        Path.home() / ".fp-spoof" / "bin" / "ja3proxy",
    ):
        if candidate.exists():
            return str(candidate)
    return None


def install_hint() -> str:
    return (
        "ja3proxy is not installed. Build the optional bridge with:\n"
        "  go install github.com/LyleMi/ja3proxy/cmd/ja3proxy@latest\n"
        "Then put $(go env GOPATH)/bin on PATH, or set FPSPOOF_JA3PROXY."
    )


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _wait_for_port(port: int, process: subprocess.Popen, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            raise TlsBridgeError("ja3proxy exited before it listened")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return
        except OSError:
            time.sleep(0.1)
    raise TlsBridgeError("ja3proxy did not start listening on loopback")


def _run_openssl(args: List[str], input_data: Optional[bytes] = None) -> bytes:
    try:
        return subprocess.run(
            ["openssl"] + args,
            input=input_data,
            capture_output=True,
            check=True,
            timeout=20,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise TlsBridgeError("the TLS bridge needs openssl: %s" % exc) from exc


def _generate_ca(directory: Path) -> tuple:
    cert = directory / "ca.crt"
    key = directory / "ca.key"
    try:
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256",
                "-nodes", "-days", "1", "-subj", "/CN=fp-spoof local TLS bridge",
                "-keyout", str(key), "-out", str(cert),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise TlsBridgeError("could not generate the bridge CA with openssl: %s" % exc) from exc
    return cert, key


def _spki_pin(leaf_der: bytes, directory: Path) -> str:
    """SHA-256 SPKI pin Chrome can scope to this bridge certificate."""
    path = directory / "leaf.der"
    path.write_bytes(leaf_der)
    public_key = _run_openssl(["x509", "-inform", "DER", "-in", str(path), "-pubkey", "-noout"])
    der = _run_openssl(["pkey", "-pubin", "-outform", "DER"], input_data=public_key)
    return base64.b64encode(hashlib.sha256(der).digest()).decode("ascii")


class _LocalTlsOrigin:
    """A tiny TLS origin used only to mint the bridge's first leaf certificate."""

    def __init__(self, cert: Path, key: Path) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                body = b"bridge"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._httpd.server_address[1])
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
        self._httpd.socket = context.wrap_socket(self._httpd.socket, server_side=True)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_LocalTlsOrigin":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _leaf_through_proxy(proxy_port: int, target_port: int) -> bytes:
    sock = socket.create_connection(("127.0.0.1", proxy_port), timeout=20)
    try:
        request = (
            "CONNECT 127.0.0.1:%d HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n\r\n" % (target_port, target_port)
        ).encode("ascii")
        sock.sendall(request)
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                raise TlsBridgeError("ja3proxy closed the CONNECT probe")
            response += chunk
        if b" 200 " not in response.split(b"\r\n", 1)[0]:
            raise TlsBridgeError("ja3proxy refused the CONNECT probe")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        tls = context.wrap_socket(sock, server_hostname="127.0.0.1")
        try:
            der = tls.getpeercert(binary_form=True)
        finally:
            tls.close()
        if not der:
            raise TlsBridgeError("ja3proxy returned no certificate")
        return der
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _upstream_url(proxy: Any) -> Optional[str]:
    payload = net.parse(proxy)
    if not payload or payload.get("mode") != "fixed_servers":
        return None
    scheme = str(payload.get("scheme") or "").lower()
    if scheme not in ("socks5", "http"):
        raise TlsBridgeError("the TLS bridge supports socks5 and http upstream proxies only")
    auth = ""
    if payload.get("username") is not None:
        auth = "%s:%s@" % (
            quote(str(payload["username"]), safe=""),
            quote(str(payload.get("password") or ""), safe=""),
        )
    return "%s://%s%s:%d" % (scheme, auth, payload["host"], payload["port"])


def _bridge_upstream(proxy: Any):
    """Return ``(url, relay)`` without putting credentials in argv.

    ja3proxy accepts only a URL for its upstream proxy.  An authenticated
    SOCKS5 upstream is wrapped in the same loopback no-auth relay the launcher
    uses, so the child process sees only ``socks5://127.0.0.1:PORT``.  An
    authenticated HTTP upstream has no safe equivalent here, so it is refused
    rather than exposing its password in the process table.
    """
    payload = net.parse(proxy)
    if not payload or payload.get("mode") != "fixed_servers":
        return None, None
    if payload.get("username") is None:
        return _upstream_url(payload), None
    if str(payload.get("scheme") or "").lower() != "socks5":
        raise TlsBridgeError(
            "authenticated HTTP/SOCKS4 upstreams are not supported by the TLS bridge; "
            "use an unauthenticated upstream or an authenticated SOCKS5 proxy"
        )
    relay = Socks5Relay.from_proxy(payload).start()
    return "socks5://127.0.0.1:%d" % relay.port, relay


class TlsBridge:
    """A running ja3proxy process plus the Chrome flags that scope its CA."""

    def __init__(
        self,
        process: subprocess.Popen,
        port: int,
        spki: str,
        directory: str,
        fingerprint: str,
        upstream: Optional[str],
        log_path: Path,
        relay: Optional[Socks5Relay] = None,
    ) -> None:
        self.process = process
        self.port = port
        self.spki = spki
        self.directory = directory
        self.fingerprint = fingerprint
        self.upstream = upstream
        self.log_path = log_path
        self.relay = relay

    @classmethod
    def start(
        cls,
        persona: Dict[str, Any],
        fingerprint: Optional[str] = None,
        upstream: Any = None,
    ) -> "TlsBridge":
        binary = find_ja3proxy()
        if not binary:
            raise TlsBridgeError(install_hint())
        if not shutil.which("openssl"):
            raise TlsBridgeError("the TLS bridge needs openssl on PATH")
        chosen = fingerprint or fingerprint_for(persona)
        upstream_url, relay = _bridge_upstream(upstream)
        directory = tempfile.mkdtemp(prefix="fpspoof-tls-")
        log_path = Path(directory) / "ja3proxy.log"
        process: Optional[subprocess.Popen] = None
        try:
            cert, key = _generate_ca(Path(directory))
            port = _free_port()
            args = [
                binary,
                "--listen", "127.0.0.1:%d" % port,
                "--tls-fingerprint", chosen,
                "--ca-cert", str(cert),
                "--ca-key", str(key),
                "--log-level", "error",
            ]
            if upstream_url:
                args.extend(["--upstream-proxy", upstream_url])
            log = log_path.open("wb")
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=directory,
            )
            try:
                _wait_for_port(port, process)
                with _LocalTlsOrigin(cert, key) as origin:
                    der = _leaf_through_proxy(port, origin.port)
                spki = _spki_pin(der, Path(directory))
            except Exception:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                raise
            finally:
                log.close()
            return cls(process, port, spki, directory, chosen, upstream_url, log_path, relay)
        except Exception:
            if process is not None and process.poll() is None:
                process.terminate()
            if relay is not None:
                relay.close()
            shutil.rmtree(directory, ignore_errors=True)
            raise

    def chrome_args(self, webrtc_policy: Optional[str] = None) -> List[str]:
        flags = [
            "--proxy-bypass-list=<-loopback>",
            "--ignore-certificate-errors-spki-list=%s" % self.spki,
            "--disable-quic",
        ]
        if str(webrtc_policy or "filter").lower() != "off":
            flags.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
        return flags

    def log_tail(self, limit: int = 2000) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-limit:]
        except OSError:
            return ""

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        if self.relay is not None:
            self.relay.close()
        shutil.rmtree(self.directory, ignore_errors=True)

    def __enter__(self) -> "TlsBridge":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
