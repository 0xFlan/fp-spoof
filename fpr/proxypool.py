"""A pool of egress routes, drawn one per persona.

Rotating the device without rotating the IP joins the sessions again: a
collector that saw ``chrome-mac-0003`` from 84.19.x.x twice has a thread to pull
no matter how different the user agent was.  So routes are stored here, claimed
without replacement, and travel *with* the persona -- whoever gets the device
gets its exit address too.

The file is deliberately plain text (``proxies.txt``, one provider URL per
line) because people paste these in from a provider dashboard; the probe cache
next to it (``proxies.json``) is what prevents handing out a dead route and what
holds the exit IP a claimed route is expected to show.

A route is a *proxy*, never a VPN: a VPN changes the OS route for everything and
is modelled in ``fpr.vpn``.  This module only deals with per-persona proxies
that the browser applies itself.
"""

from __future__ import annotations

import json
import random
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
from urllib.parse import quote

from fpr import net
from models import store

FILENAME = "proxies.txt"
CACHE = "proxies.json"
ENDPOINT = "https://ipinfo.io/json"
PROBE_TIMEOUT = 8.0
# A probe older than this is reported stale rather than trusted silently.
FRESH_SECONDS = 24 * 3600

# How many entries an ``add`` may lose before it stops trying: a pasted list of
# thirty mostly-dead providers is normal and should not take ten minutes.
PARALLEL = 6


class PoolError(RuntimeError):
    """Raised when the pool cannot be read or a claim cannot be made."""


def path() -> Path:
    return store.home() / FILENAME


def cache_path() -> Path:
    return store.home() / CACHE


# --------------------------------------------------------------------------
# the file
# --------------------------------------------------------------------------

def to_url(proxy: Any) -> str:
    """Canonical ``scheme://[user:pass@]host:port`` for a payload."""
    payload = net.parse(proxy)
    if not payload or payload.get("mode") != "fixed_servers":
        raise PoolError("not a proxy")
    auth = ""
    if payload.get("username") is not None:
        auth = "%s:%s@" % (quote(str(payload["username"]), safe=""),
                           quote(str(payload.get("password") or ""), safe=""))
    host = payload["host"]
    if ":" in str(host) and not str(host).startswith("["):
        host = "[%s]" % host
    return "%s://%s%s:%d" % (payload["scheme"], auth, host, int(payload["port"]))


def read_lines() -> List[str]:
    target = path()
    if not target.exists():
        return []
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise PoolError("cannot read %s: %s" % (target, exc))
    if target.stat().st_mode & 0o077:
        # A file pasted in by hand is usually world-readable; it holds
        # provider credentials.
        try:
            target.chmod(0o600)
        except OSError:
            pass
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def _write_lines(lines: Sequence[str]) -> None:
    target = path()
    store.ensure_parent(target)
    tmp = target.with_suffix(".tmp")
    tmp.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    tmp.replace(target)
    store.ensure_private_file(target)


def _cache_key(url: str) -> str:
    import hashlib
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]


def _load_cache() -> Dict[str, Dict[str, Any]]:
    target = cache_path()
    if not target.exists():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_cache(cache: Dict[str, Dict[str, Any]]) -> None:
    target = cache_path()
    store.ensure_parent(target)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(target)
    store.ensure_private_file(target)


# --------------------------------------------------------------------------
# probing
# --------------------------------------------------------------------------

def probe(url: str, timeout: float = PROBE_TIMEOUT) -> Dict[str, Any]:
    """Ask an IP-echo service *through* the route what address it sees.

    curl rather than urllib: it speaks SOCKS5, sends proxy credentials and
    honours the same URL form a provider hands out.  A route that answers is
    the only evidence that claiming it is worth anything.
    """
    command = [
        "curl", "-sS", "--max-time", "%.0f" % timeout, "--proxy", url,
        "-H", "Accept: application/json", "-A", "fp-spoof-pool/1", ENDPOINT,
    ]
    try:
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=timeout + 2)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PoolError("probe failed: %s" % exc)
    if done.returncode != 0:
        reason = (done.stderr or "").strip().splitlines()
        raise PoolError(reason[-1] if reason else "probe exit %d" % done.returncode)
    try:
        payload = json.loads(done.stdout)
    except ValueError:
        raise PoolError("probe returned no JSON")
    if not isinstance(payload, dict) or not payload.get("ip"):
        raise PoolError("probe returned no IP")
    return {
        "ip": str(payload.get("ip")),
        "city": payload.get("city"),
        "country": payload.get("country"),
        "org": payload.get("org"),
        "checked": time.time(),
    }


def _record(url: str, result: Dict[str, Any]) -> None:
    cache = _load_cache()
    key = _cache_key(url)
    if result.get("ok"):
        cache[key] = {"url": url, "ok": True, **result}
    else:
        cache[key] = {"url": url, "ok": False, "error": str(result.get("error") or "dead"),
                      "checked": time.time()}
    _save_cache(cache)


def meta(url: str) -> Dict[str, Any]:
    """The last probe for a route, merged with a staleness flag."""
    entry = _load_cache().get(_cache_key(url)) or {}
    if not entry:
        return {"status": "unprobed"}
    age = max(0.0, time.time() - float(entry.get("checked") or 0))
    if not entry.get("ok"):
        return {"status": "dead", "error": entry.get("error"), "checked": entry.get("checked")}
    return {"status": "stale" if age > FRESH_SECONDS else "ok",
            "age": int(age), "ip": entry.get("ip"), "city": entry.get("city"),
            "country": entry.get("country"), "org": entry.get("org"),
            "checked": entry.get("checked")}


# --------------------------------------------------------------------------
# reading and claiming
# --------------------------------------------------------------------------

def entries() -> List[Dict[str, Any]]:
    """Every pool line, parsed, with its probe status and current holder."""
    out: List[Dict[str, Any]] = []
    seen = set()
    holders = _claimed()
    for url in read_lines():
        if url in seen:
            continue
        seen.add(url)
        try:
            payload = net.parse(url)
        except net.ProxyError:
            payload = None
        raw = {
            "url": url,
            "display": (net.proxy_url(payload) if payload else url),
            "proxy": payload,
            "problems": net.problems(payload) if payload else ["proxy-invalid"],
            "meta": meta(url),
            "claimed_by": holders.get(url),
        }
        out.append(raw)
    return out


def _claimed() -> Dict[str, str]:
    """``{route url: persona name}`` for every route a profile already carries.

    Personas are the source of truth, not a separate claim ledger: deleting a
    persona frees its route, which is what a pool is expected to do.
    """
    claimed: Dict[str, str] = {}
    for row in store.list_profiles():
        persona = row.get("persona") or {}
        url = persona.get("proxyUrl")
        if not url:
            proxy = persona.get("proxy")
            if not proxy:
                continue
            try:
                url = to_url(proxy)
            except PoolError:
                continue
        claimed.setdefault(url, str(row.get("name") or "?"))
    return claimed


def assignable(include_dead: bool = False, include_unprobed: bool = True) -> List[Dict[str, Any]]:
    free = [entry for entry in entries()
            if entry["proxy"] and not entry["problems"] and not entry["claimed_by"]]
    verified = [entry for entry in free if entry["meta"]["status"] == "ok"]
    if include_unprobed:
        verified += [entry for entry in free if entry["meta"]["status"] not in ("ok", "dead")]
    if include_dead:
        verified += [entry for entry in free if entry["meta"]["status"] == "dead"]
    return verified


def claim(persona: Optional[Dict[str, Any]] = None, avoid: Iterable[str] = (),
          rng: Optional[random.Random] = None) -> Optional[Dict[str, Any]]:
    """Pick a free, verified route and write it onto ``persona``.

    Routes whose country matches the persona's own location are preferred, so a
    Berlin persona is not handed a Brazilian exit; when no such route is free
    any route is better than a shared one.
    """
    rng = rng or random.SystemRandom()
    avoid = {str(item) for item in avoid}
    free = [entry for entry in assignable() if entry["url"] not in avoid]
    if not free:
        return None
    country = str(((persona or {}).get("geo") or {}).get("country") or "").upper()
    same = [entry for entry in free
            if str(entry["meta"].get("country") or "").upper() == country] if country else []
    return rng.choice(same or free)


def apply(persona: Dict[str, Any], entry: Dict[str, Any]) -> Dict[str, Any]:
    """Store the route on the persona, IP included, and return the persona."""
    persona["proxy"] = dict(entry["proxy"])
    persona["proxyUrl"] = entry["url"]
    if entry["meta"].get("ip"):
        persona["proxyMeta"] = {"ip": entry["meta"]["ip"],
                                "country": entry["meta"].get("country"),
                                "city": entry["meta"].get("city"),
                                "checked": entry["meta"].get("checked")}
    return persona


def take(persona: Optional[Dict[str, Any]] = None, avoid: Iterable[str] = (),
         rng: Optional[random.Random] = None) -> Optional[Dict[str, Any]]:
    """``claim`` + ``apply``; a persona that is already stored is updated.

    The claim is only real once *somewhere* records it; for a stored persona
    the row is the record, so this writes it back instead of waiting for an
    unaware caller to do the same thing.
    """
    entry = claim(persona, avoid=avoid, rng=rng)
    if entry is not None and persona is not None:
        apply(persona, entry)
        name = str(persona.get("name") or "")
        if name:
            row = store.get(name)
            if row is not None:
                store.upsert(name=name, pool=row.get("pool") or "default",
                             browser=row.get("browser") or "chrome",
                             platform=row.get("platform") or "windows",
                             entropy=float(row.get("entropy_bits") or 0.0),
                             fpjs=float(row.get("score") or 0.0), persona=persona)
    return entry


# --------------------------------------------------------------------------
# command support
# --------------------------------------------------------------------------

def add(urls: Sequence[str], probe_fn: Optional[Callable[[str], Dict[str, Any]]] = None,
        keep_dead: bool = False) -> Dict[str, Any]:
    """Append new routes, probing each so the list starts verified."""
    probe_fn = probe_fn or probe
    existing = read_lines()
    added, dead, invalid, duplicate = [], [], [], []
    for raw in urls:
        raw = raw.strip()
        if not raw:
            continue
        try:
            payload = net.parse(raw)
            url = to_url(payload)
        except net.ProxyError as exc:
            invalid.append({"url": raw, "error": str(exc)})
            continue
        if url in existing or url in added:
            duplicate.append(url)
            continue
        try:
            result = probe_fn(url)
        except PoolError as exc:
            _record(url, {"ok": False, "error": str(exc)})
            dead.append({"url": url, "error": str(exc)})
            if not keep_dead:
                continue
        else:
            _record(url, {"ok": True, **result})
        added.append(url)
    if added:
        _write_lines(existing + added)
    return {"added": len(added), "dead": dead, "invalid": invalid,
            "duplicate": duplicate, "total": len(existing) + len(added)}


def recheck(urls: Optional[Sequence[str]] = None,
            probe_fn: Optional[Callable[[str], Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Probe routes again; a changed IP on a claimed route is reported loudly."""
    probe_fn = probe_fn or probe
    holders = _claimed()
    wanted = list(urls) if urls else read_lines()
    out: List[Dict[str, Any]] = []
    for url in wanted:
        before = meta(url)
        try:
            result = probe_fn(url)
        except PoolError as exc:
            _record(url, {"ok": False, "error": str(exc)})
            out.append({"url": url, "status": "dead", "error": str(exc),
                        "claimed_by": holders.get(url)})
            continue
        _record(url, {"ok": True, **result})
        changed = bool(before.get("ip")) and before.get("ip") != result.get("ip")
        out.append({"url": url, "status": "changed" if changed else "ok",
                    "ip": result.get("ip"), "previous": before.get("ip"),
                    "country": result.get("country"), "claimed_by": holders.get(url)})
    return out


def prune(remove: Sequence[str]) -> int:
    lines = read_lines()
    keep = [line for line in lines if line not in set(remove)]
    _write_lines(keep)
    return len(lines) - len(keep)


def clear() -> None:
    _write_lines([])


# --------------------------------------------------------------------------
# per-host block memory
# --------------------------------------------------------------------------
#
# A route that just got a hard refusal from a host is the last route to hand
# back to the same host, even though the route itself still probes fine.
# Cooling is per host and short: the site's opinion can change within minutes,
# and a route is worth trying again elsewhere immediately.

BLOCKS = "blocks.json"
BLOCK_SECONDS = 30 * 60


def _blocks_path() -> Path:
    return store.home() / BLOCKS


def _load_blocks() -> Dict[str, Dict[str, float]]:
    target = _blocks_path()
    if not target.exists():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    now = time.time()
    out: Dict[str, Dict[str, float]] = {}
    for host, entries in payload.items():
        kept = {key: float(ts) for key, ts in (entries or {}).items()
                if now - float(ts) < BLOCK_SECONDS}
        if kept:
            out[str(host)] = kept
    return out


def _save_blocks(blocks: Dict[str, Dict[str, float]]) -> None:
    target = _blocks_path()
    store.ensure_parent(target)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(blocks, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(target)
    store.ensure_private_file(target)


def cool(host: str, url: str) -> None:
    """Remember that ``url`` was refused by ``host``; the key never shows creds."""
    host = str(host or "").lower()
    if not host or not url:
        return
    blocks = _load_blocks()
    blocks.setdefault(host, {})[_cache_key(url)] = time.time()
    _save_blocks(blocks)


def cooled(host: str) -> List[str]:
    """Pool routes still cooling for ``host``."""
    host = str(host or "").lower()
    keys = set((_load_blocks().get(host) or {}).keys())
    if not keys:
        return []
    return [url for url in read_lines() if _cache_key(url) in keys]


def clear_blocks() -> None:
    _blocks_path().unlink(missing_ok=True)
