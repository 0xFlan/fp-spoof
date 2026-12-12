"""Observed egress, checked against a persona.

Run only when the user asks: the check contacts a third-party IP-echo service.
It answers the one question a fingerprint cannot: where does traffic actually
leave from, and does that match the city the persona claims?

Two levels of evidence exist and they are not interchangeable:

* ``route``   -- fetch the echo *through the persona's proxy*.  Proves the route
  works and gives the exit IP; a proxy that moved or died is found here.
* ``browser`` -- fetch the echo *from the running browser*, through the route
  the extension actually applied, and gather ICE candidates.  This is the only
  check that proves the page really exits where the persona says and that no
  real address rides along.

The second needs a live session; ``fpr.egress.audit`` is what backs
``fps egress --browser``.
"""

from __future__ import annotations

import json
import math
import re
import urllib.request
from typing import Any, Callable, Dict, List, Optional

ENDPOINT = "https://ipinfo.io/json"
FALLBACK_ENDPOINT = "https://api.ipify.org?format=json"
EARTH_KM = 6371.0


class EgressError(RuntimeError):
    """Raised when the egress check cannot be completed."""


# --------------------------------------------------------------------------
# fetching
# --------------------------------------------------------------------------

def _curl(url: str, proxy: str, timeout: float) -> Dict[str, Any]:
    import subprocess

    command = ["curl", "-sS", "--max-time", "%.0f" % timeout, "-H", "Accept: application/json",
               "-A", "fp-spoof-egress/1", "--proxy", proxy, url]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout + 2)
    except (OSError, subprocess.SubprocessError) as exc:
        raise EgressError("egress check failed: %s" % exc)
    if done.returncode != 0:
        reason = (done.stderr or "").strip().splitlines()
        raise EgressError("egress check failed: %s"
                          % (reason[-1] if reason else "curl exit %d" % done.returncode))
    try:
        return json.loads(done.stdout)
    except ValueError:
        raise EgressError("egress check returned no JSON")


def fetch(url: str = ENDPOINT, timeout: float = 6.0,
          proxy: Any = None) -> Dict[str, Any]:
    """Read the echo endpoint, optionally through a proxy payload.

    A proxy payload is what a persona stores; when it is present curl is used so
    SOCKS5 and proxy credentials work.  Without one, URL open is enough.
    """
    payload: Optional[Dict[str, Any]] = None
    if proxy:
        from fpr import proxypool

        try:
            url_proxy = proxy if isinstance(proxy, str) else proxypool.to_url(proxy)
        except proxypool.PoolError as exc:
            raise EgressError(str(exc))
        payload = _curl(url, url_proxy, timeout)
    else:
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "fp-spoof-egress/1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError) as exc:
            raise EgressError("egress check failed: %s" % exc)
    if not isinstance(payload, dict) or not payload.get("ip"):
        raise EgressError("egress check returned no IP")
    return payload


def expected_ip(persona: Optional[Dict[str, Any]]) -> Optional[str]:
    """The exit IP a claimed route was last verified to show."""
    meta = (persona or {}).get("proxyMeta") or {}
    return meta.get("ip") or None


def distance_km(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    phi_a, phi_b = math.radians(lat_a), math.radians(lat_b)
    d_phi = math.radians(lat_b - lat_a)
    d_lambda = math.radians(lon_b - lon_a)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi_a) * math.cos(phi_b) * math.sin(d_lambda / 2) ** 2
    # Floating point can put an antipodal pair a few ulps outside [0, 1].
    return 2 * EARTH_KM * math.asin(math.sqrt(min(1.0, max(0.0, h))))


def compare(observed: Dict[str, Any], persona: Optional[Dict[str, Any]],
            fetch_json: Optional[Callable[..., Dict[str, Any]]] = None,
            endpoint: str = ENDPOINT, proxy: Any = None,
            error: Optional[str] = None) -> Dict[str, Any]:
    """Compare an observation with the persona: geo, and the route's identity.

    ``status`` is the route verdict: ``match`` (the claimed exit answers),
    ``changed`` (the route still works but moved -- record the new IP if it is
    the same provider), ``dead``, ``unverified`` when no exit IP was recorded,
    or ``direct`` when the persona has no route at all.  ``distance_km`` and
    the geo notes are separate: a good route can still be the wrong city.
    """
    if not observed and not error:
        try:
            observed = (fetch_json or fetch)(endpoint, proxy=proxy)
        except TypeError:
            # Older stand-ins take the endpoint only.
            observed = (fetch_json or fetch)(endpoint)
        except EgressError as exc:
            error = str(exc)
    payload = observed or {}
    notes: List[str] = []
    geo = (persona or {}).get("geo") or {}
    expected = {
        "city": geo.get("city"),
        "timezone": geo.get("timezone") or (persona or {}).get("timezone"),
        # Generated personas use latitude/longitude; older imports use lat/lon.
        "lat": geo.get("lat") if geo.get("lat") is not None else geo.get("latitude"),
        "lon": geo.get("lon") if geo.get("lon") is not None else geo.get("longitude"),
    }
    wanted_ip = expected_ip(persona)
    has_route = bool((persona or {}).get("proxy"))
    status = "direct"
    if has_route and error:
        status = "dead"
        notes.append("the route did not answer: %s" % error)
    elif has_route and not payload.get("ip"):
        status = "unverified"
    elif has_route and wanted_ip and payload.get("ip") != wanted_ip:
        status = "changed"
        notes.append("route exits %s, not the recorded %s \u2014 the provider moved it"
                     % (payload.get("ip"), wanted_ip))
    elif has_route and wanted_ip:
        status = "match"
    elif has_route:
        status = "unverified"
        notes.append("the route answered but no exit IP was ever recorded for it")
    else:
        notes.append("no proxy on this persona: the observed IP is the real one")
    observed_loc = str(payload.get("loc") or "")
    distance = None
    if observed_loc and expected["lat"] is not None and expected["lon"] is not None:
        try:
            lat_s, lon_s = observed_loc.split(",")
            distance = round(distance_km(float(expected["lat"]), float(expected["lon"]),
                                         float(lat_s), float(lon_s)))
        except (ValueError, TypeError):
            distance = None
    if distance is not None and distance > 300:
        notes.append(
            "observed egress is %d km from %s \u2014 this is not the persona's city"
            % (distance, expected["city"] or "the persona's city")
        )
    return {
        "status": status,
        "observed": {
            "ip": payload.get("ip"),
            "city": payload.get("city"),
            "region": payload.get("region"),
            "country": payload.get("country"),
            "org": payload.get("org"),
            "loc": observed_loc or None,
        },
        "persona": expected,
        "expected_ip": wanted_ip,
        "distance_km": distance,
        "notes": notes,
    }


# --------------------------------------------------------------------------
# in-browser evidence
# --------------------------------------------------------------------------

FETCH_JS = """
(async (endpoint) => {
  try {
    const response = await fetch(endpoint, {cache: 'no-store'});
    return {ok: true, text: await response.text()};
  } catch (error) { return {ok: false, error: String(error)}; }
})(%s)
"""

ICE_JS = """
(async (wait) => {
  const gathered = [];
  let pc;
  try {
    pc = new RTCPeerConnection({iceServers: [{urls: 'stun:stun.l.google.com:19302'}]});
  } catch (error) { return {ok: false, error: String(error), candidates: []}; }
  pc.onicecandidate = (event) => {
    if (event.candidate) gathered.push(event.candidate.candidate);
  };
  try {
    pc.createDataChannel('probe');
    await pc.setLocalDescription(await pc.createOffer());
    const deadline = Date.now() + wait;
    while (Date.now() < deadline && !pc.iceGatheringState.includes('complete')) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    return {ok: true, candidates: gathered.slice()};
  } catch (error) {
    return {ok: false, error: String(error), candidates: gathered.slice()};
  } finally {
    try { pc.close(); } catch (error) { /* already closed */ }
  }
})(%d)
"""

CANDIDATE = re.compile(r"(?:candidate:\S+ \d+ \S+ \d+) (\S+) (\d+) (\S+) (\S+)", re.I)
PRIVATE = re.compile(r"^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|fd|fe80)", re.I)


def parse_candidates(candidates: List[str]) -> List[Dict[str, str]]:
    out = []
    for line in candidates:
        match = CANDIDATE.search(line or "")
        if not match:
            continue
        address, port, kind, protocol = match.groups()
        if address in ("0.0.0.0", "::", ""):
            continue
        out.append({"address": address, "port": port, "type": kind, "protocol": protocol,
                    "private": bool(PRIVATE.search(address))})
    return out


def ice(cdp: Any, wait: float = 4.0) -> Dict[str, Any]:
    """Gather ICE candidates from the page and classify their addresses."""
    from launcher.cdp import CDPError
    from launcher.ws import WebSocketError

    try:
        result = cdp.evaluate("(() => " + (ICE_JS % int(wait * 1000)) + ")()",
                              await_promise=True)
    except (WebSocketError, CDPError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc), "candidates": []}
    raw = list((result or {}).get("candidates") or [])
    return {"ok": bool((result or {}).get("ok", True)), "raw": raw,
            "candidates": parse_candidates(raw), "error": (result or {}).get("error")}


def leaks_from_ice(candidates: List[Dict[str, str]], expected: Optional[str],
                   guarded: bool = True) -> List[str]:
    """Addresses in the candidate list that the proxy route does not explain."""
    notes: List[str] = []
    private = sorted({item["address"] for item in candidates if item["private"]})
    public = [item["address"] for item in candidates if not item["private"]]
    if guarded and private:
        notes.append("%d private candidate(s) leak the local network: %s"
                     % (len(private), ", ".join(private)))
    for address in sorted(set(public)):
        if expected and address != expected:
            notes.append("STUN candidate %s is not the route exit %s" % (address, expected))
    return notes


def browser_ip(cdp: Any, endpoint: str = ENDPOINT) -> Dict[str, Any]:
    """Read the echo endpoint from inside the page, then from the fallback."""
    from launcher.cdp import CDPError
    from launcher.ws import WebSocketError

    last = None
    for url in (endpoint, FALLBACK_ENDPOINT):
        try:
            result = cdp.evaluate("(() => " + (FETCH_JS % json.dumps(url)) + ")()",
                                  await_promise=True)
        except (WebSocketError, CDPError, RuntimeError) as exc:
            last = str(exc)
            continue
        if not (result or {}).get("ok"):
            last = (result or {}).get("error") or "fetch failed"
            continue
        text = (result or {}).get("text") or ""
        try:
            payload = json.loads(text)
        except ValueError:
            return {"ip": text.strip(), "raw": True}
        if isinstance(payload, dict) and payload.get("ip"):
            return payload
        last = "no IP in response"
    raise EgressError("browser egress check failed: %s" % (last or "unknown"))


def audit(cdp: Any, persona: Optional[Dict[str, Any]],
          endpoint: str = ENDPOINT, wait: float = 4.0) -> Dict[str, Any]:
    """Full in-browser check: where the page exits, and what ICE leaks."""
    guarded = str(((persona or {}).get("webrtcPolicy")) or "filter").lower() != "off"
    try:
        result = compare(browser_ip(cdp, endpoint=endpoint), persona)
    except EgressError as exc:
        result = compare({}, persona, error=str(exc))
    result["ice"] = ice(cdp, wait=wait)
    result["leaks"] = leaks_from_ice(result["ice"].get("candidates") or [],
                                     result.get("expected_ip"), guarded=guarded)
    if result["leaks"]:
        result["notes"].extend(result["leaks"])
    elif result["ice"].get("candidates"):
        result["notes"].append("ICE candidates all fit the route")
    else:
        result["notes"].append("no ICE candidates came back (a guarded profile can yield"
                               " none until a site calls STUN itself)")
    result["ok"] = result["status"] in ("match", "direct") and not result["leaks"]
    return result
