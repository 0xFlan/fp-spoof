"""Polite fetch layer for automated browsing.

Facet's browser side changes what a site can see about the device. This module
changes the other half of the problem: how an automated client behaves toward
the site, which is what actually decides whether the site is willing to serve
it.

* the client identifies itself honestly instead of pretending to be a person;
* ``robots.txt`` is fetched once per origin and obeyed;
* requests to one host are spaced out, including a site's ``Crawl-delay``;
* ``429``/``502``/``503``/``504`` are retried after the site's
  ``Retry-After`` or a growing backoff, never faster;
* unchanged pages are revalidated with ``ETag``/``Last-Modified`` instead of
  downloaded again;
* a challenge or block page is reported as a block and stops there.

It deliberately does not impersonate a browser, rotate fingerprints to look
human, solve CAPTCHAs, or retry a refusal. Those are the mechanisms a site
uses to keep automated traffic out of parts it did not open, and defeating them
is not a compliance layer. If a site wants an API, use the API.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

DEFAULT_AGENT = "Facet-Agent/0.4 (+https://github.com/0xFlan/fp-spoof; polite fetcher)"
DEFAULT_TIMEOUT = 15.0
DEFAULT_DELAY = 1.0
DEFAULT_MAX_BYTES = 4_000_000
ROBOTS_TTL = 3600.0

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
    """Raised for input this client refuses to send (bad scheme, empty URL)."""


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
    ) -> None:
        # ``None`` means "use the honest default", never "send no User-Agent".
        self.user_agent = user_agent or DEFAULT_AGENT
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

    def _request(self, url: str, headers: Dict[str, str], limit: int,
                 ) -> Tuple[int, Any, bytes]:
        """Single HTTP GET. Raises only on transport failure or a bad URL."""
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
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
            "body": b"",
            "text": "",
        }

        if self.respect_robots:
            rules = self.robots_for(url)
            if not rules.allows(path, self.user_agent):
                result["status"] = "robots-disallowed"
                result["reason"] = "robots.txt disallows %s for this client" % path
                result["notes"].append(
                    "Nothing was fetched. Use the site's API, a sitemap it publishes, "
                    "or ask the owner for access.")
                return result
            crawl = rules.delay(self.user_agent)
        else:
            crawl = 0.0

        host = parts.netloc.lower()
        cached = self._cache_get(url)
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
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
                        "The site is rate limiting this client. Slow down, cache, or "
                        "use its API; retrying harder is what turns a limit into a block.")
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
                    "The site refused this client. That is an access decision, not a "
                    "fingerprint problem; ask the owner or use the API.")
            return result

        return result
