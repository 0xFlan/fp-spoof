"""Fetch client for automated browsing.

Facet's browser side changes what a site can see about the device. This module
covers the other half: how an automated client sends its requests, which is
what decides whether a site answers them.

* the client sends a declared identifier with a contact URL, or, with a
  ``persona``, that persona's user agent, client hints, languages and route;
* ``robots.txt`` is fetched once per origin and checked before each request;
* requests to one host are spaced out, including a site's ``Crawl-delay``;
* ``429``/``502``/``503``/``504`` are retried after the site's
  ``Retry-After`` or a growing backoff;
* unchanged pages are revalidated with ``ETag``/``Last-Modified`` instead of
  downloaded again;
* a challenge or block page is reported as a block and stops there.

``--ignore-robots`` skips the robots check; every other behaviour above is a
request-shaping default that the flags in ``fps agent --help`` control.
"""

from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import os
import random
import re
import socket
import struct
import time
import urllib.error
import urllib.request
import zlib
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit, urlunsplit

from fpr import net

DEFAULT_AGENT = "Facet-Agent/0.4 (+https://github.com/0xFlan/fp-spoof)"
DEFAULT_TIMEOUT = 15.0
DEFAULT_DELAY = 1.0
DEFAULT_MAX_BYTES = 4_000_000
ROBOTS_TTL = 3600.0

DEFAULT_AGENT_ACCEPT = "text/html,application/json;q=0.9,*/*;q=0.8"
DEFAULT_BROWSER_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
    "image/webp,image/apng,*/*;q=0.8"
)
# Browsers that send client hints. Safari and iOS personas send none, so a
# persona request must not invent them.
HINT_BROWSERS = ("chrome", "edge")
CH_PLATFORM = {"windows": "Windows", "mac": "macOS", "linux": "Linux", "ios": "iOS"}
_UNSET = object()

RETRY_STATUSES = (429, 502, 503, 504)
BLOCK_MARKERS = (
    "captcha",
    "cf-challenge",
    "checking your browser",
    "unusual traffic",
    "verify you are human",
    "are you a robot",
    "request blocked",
    "bot detection",
    "access denied",
)


class AgentError(ValueError):
    """Raised for input this client cannot send (bad scheme, empty URL)."""


# --------------------------------------------------------------------------
# persona-shaped headers
# --------------------------------------------------------------------------

def accept_language(languages: Optional[List[str]]) -> str:
    """Chrome's ``Accept-Language`` shape: the first locale, then falling q values."""
    ordered = [str(lang).strip() for lang in (languages or []) if str(lang).strip()]
    if not ordered:
        ordered = ["en-US", "en"]
    parts = [ordered[0]]
    for index, language in enumerate(ordered[1:], start=2):
        parts.append("%s;q=0.%d" % (language, max(1, 11 - index)))
    return ",".join(parts)


def _quote_brand(brand: Any, version: Any) -> str:
    return '"%s";v="%s"' % (brand, version)


def sec_ch_ua(persona: Dict[str, Any]) -> str:
    """The ``sec-ch-ua`` value, built the way ``background.js`` builds it."""
    uad = persona.get("userAgentData") or {}
    parts = [_quote_brand(b.get("brand", ""), b.get("version", ""))
             for b in uad.get("brands") or []]
    if not any(part.startswith('"Chromium') for part in parts):
        major = str(persona.get("version") or "0").split(".")[0]
        parts.append(_quote_brand("Chromium", major))
    if not any(part.startswith('"Not_A Brand') or part.startswith('"Not.A Brand')
               for part in parts):
        parts.append(_quote_brand("Not_A Brand", "24"))
    return ", ".join(parts)


def browser_headers(persona: Dict[str, Any], secure: bool = True) -> Dict[str, str]:
    """The headers a real browser carrying this persona would send.

    ``secure`` mirrors Chrome: client hints travel only over HTTPS, so an
    ``http://`` request with hints attached would itself be the odd one out.
    """
    persona = persona or {}
    uad = persona.get("userAgentData") or {}
    headers = {
        "User-Agent": str(persona.get("ua") or ""),
        "Accept": DEFAULT_BROWSER_ACCEPT,
        "Accept-Language": accept_language(persona.get("languagesZ")),
        "Accept-Encoding": "gzip, deflate",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }
    if secure and str(persona.get("browser") or "") in HINT_BROWSERS:
        headers["sec-ch-ua"] = sec_ch_ua(persona)
        headers["sec-ch-ua-mobile"] = "?1" if uad.get("mobile") else "?0"
        headers["sec-ch-ua-platform"] = '"%s"' % CH_PLATFORM.get(
            str(persona.get("platform")), "Windows")
        if uad.get("platformVersion"):
            headers["sec-ch-ua-platform-version"] = '"%s"' % uad["platformVersion"]
        if uad.get("architecture"):
            headers["sec-ch-ua-arch"] = '"%s"' % uad["architecture"]
            headers["sec-ch-ua-bitness"] = '"%s"' % (uad.get("bitness") or "64")
        full = str(persona.get("version") or "")
        brands = [_quote_brand(b.get("brand", ""), full)
                  for b in uad.get("brands") or []]
        if full and brands:
            headers["sec-ch-ua-full-version-list"] = ", ".join(brands)
    return headers


# --------------------------------------------------------------------------
# SOCKS5 upstream
# --------------------------------------------------------------------------

def _encode_target(host: str, port: int) -> Tuple[bytes, bytes]:
    """SOCKS5 ATYP + address bytes, and the port in network order."""
    try:
        return b"\x01" + socket.inet_pton(socket.AF_INET, host), struct.pack("!H", port)
    except OSError:
        pass
    try:
        return b"\x04" + socket.inet_pton(socket.AF_INET6, host), struct.pack("!H", port)
    except OSError:
        pass
    raw = host.encode("idna")
    if not raw or len(raw) > 255:
        raise AgentError("the target hostname cannot be encoded for SOCKS5")
    return b"\x03" + bytes([len(raw)]) + raw, struct.pack("!H", port)


class SocksTunnel:
    """A SOCKS5 CONNECT client, so an agent can use the persona's own proxy.

    Chrome cannot send SOCKS credentials, which is why the browser side needs a
    loopback relay. This client speaks RFC 1928 and RFC 1929 directly, so the
    credentials stay in this process and there is nothing extra to run.
    """

    def __init__(self, host: str, port: int, username: Optional[str] = None,
                 password: Optional[str] = None,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.host = str(host)
        self.port = int(port)
        self.username = username
        self.password = "" if password is None else str(password)
        self.timeout = float(timeout)

    def _read(self, sock: socket.socket, count: int) -> bytes:
        data = b""
        while len(data) < count:
            chunk = sock.recv(count - len(data))
            if not chunk:
                raise AgentError("the SOCKS5 proxy closed the connection")
            data += chunk
        return data

    def connect(self, target_host: str, target_port: int,
                timeout: Optional[float] = None) -> socket.socket:
        sock = socket.create_connection((self.host, self.port),
                                        timeout=timeout or self.timeout)
        try:
            self._handshake(sock, target_host, int(target_port))
        except BaseException:
            sock.close()
            raise
        return sock

    def _handshake(self, sock: socket.socket, host: str, port: int) -> None:
        methods = b"\x00\x02" if self.username is not None else b"\x00"
        sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
        version, chosen = self._read(sock, 2)
        if version != 5:
            raise AgentError("the proxy did not answer as SOCKS5")
        if chosen == 2:
            if self.username is None:
                raise AgentError("the SOCKS5 proxy requires credentials")
            user = str(self.username).encode("utf-8")
            password = self.password.encode("utf-8")
            if len(user) > 255 or len(password) > 255:
                raise AgentError("SOCKS credentials are longer than 255 bytes")
            sock.sendall(b"\x01" + bytes([len(user)]) + user
                         + bytes([len(password)]) + password)
            if self._read(sock, 2)[1] != 0:
                raise AgentError("the SOCKS5 proxy rejected the credentials")
        elif chosen != 0:
            raise AgentError("the SOCKS5 proxy refused the offered authentication methods")

        address, port_bytes = _encode_target(host, port)
        sock.sendall(b"\x05\x01\x00" + address + port_bytes)
        version, reply, _reserved, atyp = self._read(sock, 4)
        if version != 5:
            raise AgentError("the proxy sent a malformed SOCKS5 reply")
        if reply != 0:
            raise AgentError("the SOCKS5 proxy could not reach the target (reply %d)" % reply)
        if atyp == 1:
            self._read(sock, 4)
        elif atyp == 3:
            self._read(sock, self._read(sock, 1)[0])
        elif atyp == 4:
            self._read(sock, 16)
        else:
            raise AgentError("the proxy returned an invalid bound address")
        self._read(sock, 2)


class _SocksHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: Optional[int] = None,
                 tunnel: Optional[SocksTunnel] = None, timeout: Any = None,
                 **kwargs: Any) -> None:
        super().__init__(host, port, timeout=timeout, **kwargs)
        self._tunnel = tunnel

    def connect(self) -> None:
        self.sock = self._tunnel.connect(self.host, self.port, self.timeout)  # type: ignore[union-attr]


class _SocksHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: Optional[int] = None,
                 tunnel: Optional[SocksTunnel] = None, timeout: Any = None,
                 **kwargs: Any) -> None:
        super().__init__(host, port, timeout=timeout, **kwargs)
        self._tunnel = tunnel

    def connect(self) -> None:
        raw = self._tunnel.connect(self.host, self.port, self.timeout)  # type: ignore[union-attr]
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _SocksHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, tunnel: SocksTunnel) -> None:
        super().__init__()
        self._tunnel = tunnel

    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(self._connection, req)

    def _connection(self, host: str, **kwargs: Any) -> _SocksHTTPConnection:
        return _SocksHTTPConnection(host, tunnel=self._tunnel, **kwargs)


class _SocksHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, tunnel: SocksTunnel) -> None:
        super().__init__()
        self._tunnel = tunnel

    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(self._connection, req, context=self._context)

    def _connection(self, host: str, **kwargs: Any) -> _SocksHTTPSConnection:
        return _SocksHTTPSConnection(host, tunnel=self._tunnel, **kwargs)


def proxy_opener(proxy: Any) -> Optional[urllib.request.OpenerDirector]:
    """An opener that follows ``proxy``, or ``None`` for the default route.

    ``None`` means "no proxy configured": the request follows the environment,
    which is the same thing the operating system route does. ``direct``
    deliberately ignores those environment settings.
    """
    payload = net.parse(proxy)
    if not payload:
        return None
    mode = payload.get("mode")
    if mode == "direct":
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if mode != "fixed_servers":
        return None

    scheme = str(payload.get("scheme") or "http").lower()
    host = str(payload["host"])
    port = int(payload["port"])
    if scheme in ("socks4", "socks5"):
        if scheme == "socks4":
            raise AgentError(
                "the agent speaks SOCKS5 only; point the persona at a SOCKS5 proxy")
        tunnel = SocksTunnel(host, port, username=payload.get("username"),
                             password=payload.get("password"))
        return urllib.request.build_opener(_SocksHTTPHandler(tunnel),
                                           _SocksHTTPSHandler(tunnel))

    credentials = ""
    if payload.get("username") is not None:
        credentials = "%s:%s@" % (
            quote(str(payload["username"]), safe=""),
            quote(str(payload.get("password") or ""), safe=""),
        )
    # An ``https://`` proxy is still spoken to in plain HTTP here: urllib has no
    # CONNECT-over-TLS proxy transport, and a route that silently did something
    # else would be worse than this documented limit.
    url = "http://%s%s:%d" % (credentials, host, port)
    return urllib.request.build_opener(urllib.request.ProxyHandler({"http": url, "https": url}))


# --------------------------------------------------------------------------
# robots.txt
# --------------------------------------------------------------------------

def _pattern_regex(pattern: str) -> "re.Pattern[str]":
    """Compile one robots path pattern, honouring ``*`` and a trailing ``$``."""
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    body = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.compile("^" + body + ("$" if anchored else ""))


class RobotsRules:
    """The parts of ``robots.txt`` that decide whether one request may happen.

    Matching follows RFC 9309: only groups naming this client (or ``*``) count,
    the longest matching path wins, and a tie goes to ``Allow``. A missing or
    unreadable ``robots.txt`` means "no rules", which is what an absent file
    means to every crawler.
    """

    def __init__(self, blocks: Optional[List[Dict[str, Any]]] = None) -> None:
        self.blocks = blocks or []

    @classmethod
    def from_text(cls, text: str) -> "RobotsRules":
        blocks: List[Dict[str, Any]] = []
        agents: List[str] = []
        rules: List[Dict[str, Any]] = []
        delay: Optional[float] = None
        has_directives = False

        def flush() -> None:
            nonlocal agents, rules, delay, has_directives
            if agents:
                blocks.append({"agents": agents, "rules": rules, "delay": delay})
            agents, rules, delay, has_directives = [], [], None, False

        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip()
            if key == "user-agent":
                if has_directives:
                    flush()
                agents.append(value.lower())
            elif key in ("allow", "disallow"):
                if not agents or not value:
                    continue
                rules.append({"allow": key == "allow", "regex": _pattern_regex(value)})
                has_directives = True
            elif key == "crawl-delay":
                try:
                    delay = max(delay or 0.0, float(value))
                except ValueError:
                    continue
                has_directives = True
        flush()
        return cls(blocks)

    def _select(self, token: str) -> List[Dict[str, Any]]:
        """Groups that name this client, matched by product token.

        A ``User-agent: Facet-Agent`` group applies to ``Facet-Agent/0.4 (+url)``:
        robots.txt groups name the product, not the full header value.
        """
        token = token.lower()
        product = token.split("/", 1)[0].split(" ", 1)[0]

        def named(block: Dict[str, Any]) -> bool:
            for agent in block["agents"]:
                if agent in ("*", ""):
                    continue
                if token == agent or product == agent:
                    return True
                if token.startswith(agent + "/") or token.startswith(agent + " "):
                    return True
            return False

        exact = [b for b in self.blocks if named(b)]
        if exact:
            return exact
        return [b for b in self.blocks if "*" in b["agents"]]

    def allows(self, path: str, token: str) -> bool:
        rules = [r for block in self._select(token) for r in block["rules"]]
        matching = [r for r in rules if r["regex"].match(path)]
        if not matching:
            return True
        best = max(matching, key=lambda r: len(r["regex"].pattern))
        # A longer Allow beats a shorter Disallow, and equal length is allowed.
        same = [r for r in matching if len(r["regex"].pattern) == len(best["regex"].pattern)]
        return any(r["allow"] for r in same)

    def delay(self, token: str) -> float:
        values = [b["delay"] for b in self._select(token) if b.get("delay") is not None]
        return max(values) if values else 0.0


# --------------------------------------------------------------------------
# fetcher
# --------------------------------------------------------------------------

def _home() -> Path:
    raw = os.environ.get("FPSPOOF_HOME")
    return Path(raw).expanduser() if raw else Path.home() / ".fp-spoof"


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), "", "", ""))


def _retry_after(headers: Any, now: float) -> Optional[float]:
    """Seconds to wait from a ``Retry-After`` header, delta-seconds or a date."""
    raw = (headers.get("Retry-After") if headers else None) or ""
    raw = str(raw).strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, parsed.timestamp() - time.time())


def _looks_blocked(text: str) -> bool:
    sample = text[:4096].lower()
    return any(marker in sample for marker in BLOCK_MARKERS)


def looks_blocked(text: str) -> bool:
    """True when a page reads like a challenge, a block, or a bot wall."""
    return _looks_blocked(text)


def _decode_body(body: bytes, headers: Any, notes: List[str]) -> bytes:
    """Undo a ``Content-Encoding`` the client itself negotiated."""
    encoding = str((headers.get("Content-Encoding") if headers else "") or "").strip().lower()
    if not body or not encoding or encoding == "identity":
        return body
    try:
        if encoding in ("gzip", "x-gzip"):
            return gzip.decompress(body)
        if encoding == "deflate":
            try:
                return zlib.decompress(body)
            except zlib.error:
                return zlib.decompress(body, -zlib.MAX_WBITS)
    except (OSError, zlib.error):
        notes.append("the response said %r but could not be decoded; raw bytes kept" % encoding)
        return body
    notes.append("unsupported Content-Encoding %r; raw bytes kept" % encoding)
    return body


class Fetcher:
    """Fetch URLs the way a well-behaved automated client does.

    ``sleep``, ``clock`` and ``rng`` are injectable so the suite can prove the
    spacing and backoff without waiting for real seconds.
    """

    def __init__(
        self,
        user_agent: str = DEFAULT_AGENT,
        delay: float = DEFAULT_DELAY,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = DEFAULT_MAX_BYTES,
        respect_robots: bool = True,
        cache_dir: Optional[Path] = None,
        attempts: int = 3,
        sleep: Any = time.sleep,
        clock: Any = time.monotonic,
        rng: Optional[random.Random] = None,
        persona: Optional[Dict[str, Any]] = None,
        proxy: Any = None,
    ) -> None:
        # ``None`` means "use the default identifier", never "send no User-Agent".
        self.persona = persona or None
        self.user_agent = user_agent or DEFAULT_AGENT
        if self.persona and str(self.persona.get("ua") or ""):
            # The declared identifier is replaced, not appended to: a browser
            # user agent next to an agent-shaped request is the mismatch that
            # gets a client refused.
            self.user_agent = str(self.persona["ua"])
        self.proxy = net.parse(
            proxy if proxy is not None else (self.persona or {}).get("proxy"))
        self._opener: Any = _UNSET
        self.delay = max(0.0, float(delay))
        self.timeout = float(timeout)
        self.max_bytes = int(max_bytes)
        self.respect_robots = respect_robots
        self.cache_dir = Path(cache_dir).expanduser() if cache_dir else None
        self.attempts = max(1, int(attempts))
        self._sleep = sleep
        self._clock = clock
        self._rng = rng or random.Random(0)
        self._last: Dict[str, float] = {}
        self._robots: Dict[str, Tuple[float, RobotsRules]] = {}
        self._cache: Dict[str, Dict[str, Any]] = {}
        self.waited = 0.0

    # -- throttling --------------------------------------------------------

    def _space(self, host: str, delay: float) -> None:
        """Sleep so this host sees at most one request per ``delay`` seconds."""
        if delay <= 0:
            return
        last = self._last.get(host)
        now = self._clock()
        if last is not None:
            remaining = last + delay - now
            if remaining > 0:
                self.waited += remaining
                self._sleep(remaining)
                now = self._clock()
        self._last[host] = now

    # -- robots ------------------------------------------------------------

    def robots_for(self, url: str) -> RobotsRules:
        origin = _origin(url)
        cached = self._robots.get(origin)
        now = self._clock()
        if cached and now - cached[0] < ROBOTS_TTL:
            return cached[1]
        rules = RobotsRules()
        if self.respect_robots:
            try:
                status, _, body = self._request(origin + "/robots.txt", {}, 512_000)
            except (OSError, ValueError):
                status, body = 0, b""
            if status and 200 <= status < 300:
                rules = RobotsRules.from_text(body.decode("utf-8", "replace"))
        self._robots[origin] = (now, rules)
        return rules

    # -- one raw request ---------------------------------------------------

    @property
    def opener(self) -> Optional[urllib.request.OpenerDirector]:
        """Route for this client, built once.

        Built lazily so a persona with a SOCKS4 upstream fails at the first
        request with an explanation instead of at construction time.
        """
        if self._opener is _UNSET:
            self._opener = proxy_opener(self.proxy)
        return self._opener

    def _headers_for(self, url: str) -> Dict[str, str]:
        """Headers for one request: the persona's, or the declared identifier's."""
        if self.persona:
            return browser_headers(self.persona,
                                   secure=urlsplit(url).scheme.lower() == "https")
        return {
            "User-Agent": self.user_agent,
            "Accept": DEFAULT_AGENT_ACCEPT,
            "Accept-Encoding": "identity",
            "Connection": "close",
        }

    def _request(self, url: str, headers: Dict[str, str], limit: int,
                 ) -> Tuple[int, Any, bytes]:
        """Single HTTP GET. Raises only on transport failure or a bad URL."""
        request = urllib.request.Request(url, headers=headers, method="GET")
        opener = self.opener
        try:
            response = (urllib.request.urlopen(request, timeout=self.timeout)
                        if opener is None
                        else opener.open(request, timeout=self.timeout))
            with response:
                body = response.read(limit + 1)
                return response.status, response.headers, body[:limit]
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(limit + 1)[:limit]
            except OSError:
                body = b""
            return exc.code, exc.headers, body

    # -- cache -------------------------------------------------------------

    def _cache_get(self, url: str) -> Optional[Dict[str, Any]]:
        entry = self._cache.get(url)
        if entry is not None:
            return entry
        if not self.cache_dir:
            return None
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        meta = self.cache_dir / (key + ".json")
        body = self.cache_dir / (key + ".body")
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            data["body"] = body.read_bytes()
        except (OSError, ValueError):
            return None
        self._cache[url] = data
        return data

    def _cache_put(self, url: str, entry: Dict[str, Any]) -> None:
        self._cache[url] = entry
        if not self.cache_dir:
            return
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.cache_dir, 0o700)
            meta = self.cache_dir / (key + ".json")
            body = self.cache_dir / (key + ".body")
            body.write_bytes(entry["body"])
            meta.write_text(json.dumps({k: v for k, v in entry.items() if k != "body"},
                                       sort_keys=True), encoding="utf-8")
            os.chmod(body, 0o600)
            os.chmod(meta, 0o600)
        except OSError:
            # A cache that cannot be written still lets the fetch succeed.
            pass

    # -- public ------------------------------------------------------------

    def fetch(self, url: str, extra_headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        parts = urlsplit(url)
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
            raise AgentError("only absolute http(s) URLs can be fetched: %r" % url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query

        result: Dict[str, Any] = {
            "url": url,
            "status": None,
            "ok": False,
            "blocked": False,
            "reason": None,
            "notes": [],
            "bytes": 0,
            "content_type": None,
            "from_cache": False,
            "revalidated": False,
            "attempts": 0,
            "identity": {
                "persona": (self.persona or {}).get("name"),
                "browser": (self.persona or {}).get("browser"),
                "platform": (self.persona or {}).get("platform"),
                "proxy": net.describe(self.proxy),
            },
            "body": b"",
            "text": "",
        }

        if self.respect_robots:
            rules = self.robots_for(url)
            if not rules.allows(path, self.user_agent):
                result["status"] = "robots-disallowed"
                result["reason"] = "robots.txt disallows %s for this client" % path
                result["notes"].append(
                    "Nothing was fetched. --ignore-robots skips this check.")
                return result
            crawl = rules.delay(self.user_agent)
        else:
            crawl = 0.0

        host = parts.netloc.lower()
        cached = self._cache_get(url)
        headers = self._headers_for(url)
        if cached:
            if cached.get("etag"):
                headers["If-None-Match"] = cached["etag"]
            if cached.get("last_modified"):
                headers["If-Modified-Since"] = cached["last_modified"]
        headers.update(extra_headers or {})

        spacing = max(self.delay, crawl)
        for attempt in range(1, self.attempts + 1):
            result["attempts"] = attempt
            if attempt > 1:
                # The site said "later"; wait at least the backoff.
                wait = min(60.0, 2.0 ** (attempt - 2)) * (0.5 + self._rng.random())
                self.waited += wait
                self._sleep(wait)
            self._space(host, spacing)
            try:
                status, response_headers, body = self._request(url, headers, self.max_bytes)
            except AgentError as exc:
                # A proxy that refuses the route is a decision, not a hiccup.
                result["reason"] = "proxy error: %s" % exc
                result["notes"].append(
                    "The persona's proxy did not carry this request; nothing was retried.")
                return result
            except (urllib.error.URLError, OSError) as exc:
                result["reason"] = "network error: %s" % exc
                if attempt >= self.attempts:
                    return result
                continue

            result["status"] = status
            if status == 304 and cached:
                result.update(ok=True, from_cache=True, revalidated=True,
                              body=cached["body"], bytes=len(cached["body"]),
                              content_type=cached.get("content_type"))
                result["text"] = cached["body"].decode("utf-8", "replace")
                return result
            if 200 <= status < 300:
                content_type = response_headers.get("Content-Type") if response_headers else None
                body = _decode_body(body, response_headers, result["notes"])
                text = body.decode("utf-8", "replace")
                result.update(ok=True, body=body, bytes=len(body),
                              content_type=content_type, text=text)
                if content_type and "html" in str(content_type).lower() and _looks_blocked(text):
                    result.update(ok=False, blocked=True,
                                  reason="the response looks like a challenge or block page")
                    result["notes"].append(
                        "Stopped: this page is asking for a human. Do not rotate "
                        "identities or solve it automatically; use the site's API "
                        "or ask for access.")
                    return result
                entry = {
                    "body": body,
                    "etag": (response_headers.get("ETag") if response_headers else None),
                    "last_modified": (response_headers.get("Last-Modified")
                                      if response_headers else None),
                    "content_type": content_type,
                    "stored_at": time.time(),
                }
                if entry["etag"] or entry["last_modified"]:
                    self._cache_put(url, entry)
                if len(body) > self.max_bytes:
                    result["notes"].append("body truncated at %d bytes" % self.max_bytes)
                return result
            if status in RETRY_STATUSES:
                delay = _retry_after(response_headers, time.time())
                result["reason"] = "HTTP %d" % status
                if attempt >= self.attempts:
                    result["blocked"] = status == 429
                    result["notes"].append(
                        "The site is still rate limiting this client after retries.")
                    return result
                if delay:
                    self.waited += delay
                    self._sleep(delay)
                continue
            # Any other status is a decision, not a hiccup: report it once.
            result.update(ok=False, blocked=status in (401, 403, 407),
                          reason="HTTP %d" % status)
            if status in (401, 403, 407):
                result["notes"].append(
                    "Refused with HTTP %d; this status is not retried." % status)
            return result

        return result
