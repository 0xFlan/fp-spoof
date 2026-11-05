"""Compare a persona's descriptor shape with the same browser's unpatched shape.

Monkeypatching a native is detectable in principle, because overriding leaves a
trace in the object graph. Published collectors read those traces directly:
CreepJS's ``queryLies`` battery checks that a native keeps its own keys, that an
accessor lives on the prototype rather than the instance, and that a function
still stringifies as native.

Hardcoding what "native" looks like is a trap: Blink gives WebIDL operations an
own ``prototype`` and an enumerable descriptor, which a V8 builtin does not
have. So this tool measures the same facts twice in the same browser -- once
with the persona applied and once without -- and reports every place where the
patch changed the shape. A row that differs is a tell a detector can read, and
the check fails.

Run from the repository root:

    python tools/stealth_probe.py
    python tools/stealth_probe.py --name chrome-windows-0000 --json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fpr.fingerprint import gen  # noqa: E402
from launcher.launch import LaunchError, launch  # noqa: E402
from models import store  # noqa: E402

# Members the patch wraps or replaces. Naming them individually is deliberate: a
# generic sweep reports the browser's own oddities, while this list fails the
# moment one of the patch's targets starts leaking shape.
WRAPPED = [
    ["CanvasRenderingContext2D", "getImageData"],
    ["CanvasRenderingContext2D", "toDataURL"],
    ["AnalyserNode", "getFloatFrequencyData"],
    ["Geolocation", "getCurrentPosition"],
    ["RTCPeerConnection", "addEventListener"],
    ["Date", "getTimezoneOffset"],
    ["Permissions", "query"],
]

ACCESSORS = [
    "userAgent",
    "appVersion",
    "platform",
    "vendor",
    "webdriver",
    "hardwareConcurrency",
    "languages",
    "language",
    "plugins",
    "mimeTypes",
    "userAgentData",
]

PROBE_JS = r"""
(() => {
  const wrapped = %(wrapped)s;
  const accessors = %(accessors)s;
  const methods = [];
  const getters = [];
  const ownKeys = (fn) => { try { return Object.getOwnPropertyNames(fn).sort().join(','); } catch (e) { return 'threw'; } };
  const stringify = (fn) => { try { return Function.prototype.toString.call(fn); } catch (e) { return 'threw'; } };
  const constructible = (fn) => { try { new fn(); return 'constructible'; } catch (e) { return 'throws'; } };

  for (const pair of wrapped) {
    const ctor = window[pair[0]];
    if (!ctor || !ctor.prototype) continue;
    const fn = ctor.prototype[pair[1]];
    if (typeof fn !== 'function') continue;
    const desc = Object.getOwnPropertyDescriptor(ctor.prototype, pair[1]);
    methods.push({
      label: pair[0] + '.' + pair[1],
      keys: ownKeys(fn),
      enumerable: desc ? desc.enumerable : 'missing',
      writable: desc ? desc.writable : 'missing',
      constructible: constructible(fn)
    });
  }

  for (const name of accessors) {
    const desc = Object.getOwnPropertyDescriptor(Navigator.prototype, name);
    const instance = Object.getOwnPropertyDescriptor(navigator, name);
    getters.push({
      label: 'navigator.' + name,
      present: !!desc,
      keys: desc && desc.get ? ownKeys(desc.get) : 'missing',
      name: desc && desc.get ? String(desc.get.name) : 'missing',
      text: desc && desc.get ? stringify(desc.get) : 'missing',
      arity: desc && desc.get ? String(desc.get.length) : 'missing',
      ownOnInstance: String(!!instance),
      valueType: typeof navigator[name]
    });
  }
  return { methods, getters };
})()
""" % {"wrapped": json.dumps(WRAPPED), "accessors": json.dumps(ACCESSORS)}

METHOD_FACTS = ("keys", "enumerable", "writable", "constructible")
GETTER_FACTS = ("present", "keys", "name", "text", "arity", "ownOnInstance", "valueType")


class _Page(BaseHTTPRequestHandler):
    """One static page, so the patch has a real document to run in."""

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        body = (b"<!doctype html><html><head><title>stealth probe</title>"
                b"</head><body>probe</body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _measure(persona: Dict[str, Any], apply_persona: bool, chrome: Optional[str],
             headless: bool) -> Dict[str, Any]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    try:
        session = launch(persona, url=url, headless=headless, chrome=chrome,
                         apply_persona=apply_persona)
        try:
            data = session.evaluate(PROBE_JS)
        finally:
            session.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    if not isinstance(data, dict):
        raise LaunchError("the probe returned no descriptor data")
    return data


def probe(persona: Dict[str, Any], chrome: Optional[str] = None,
          headless: bool = True) -> List[Dict[str, Any]]:
    """Compare patched descriptor facts against the same browser's stock facts."""
    stock = _measure(persona, False, chrome, headless)
    patched = _measure(persona, True, chrome, headless)
    rows: List[Dict[str, Any]] = []

    for kind, facts in (("methods", METHOD_FACTS), ("getters", GETTER_FACTS)):
        baseline = {entry["label"]: entry for entry in stock.get(kind) or []}
        for entry in patched.get(kind) or []:
            reference = baseline.get(entry["label"])
            if reference is None:
                continue
            for fact in facts:
                expected = str(reference.get(fact))
                actual = str(entry.get(fact))
                rows.append({
                    "name": "%s %s" % (entry["label"], fact),
                    "expected": expected,
                    "actual": actual,
                    "ok": expected == actual,
                })
    return rows


def _persona(name: Optional[str]) -> Dict[str, Any]:
    if not name:
        return gen(random.Random(3), "chrome", "windows")
    row = store.get(name)
    if row is None:
        raise SystemExit("no profile named %r; run `fps list`" % name)
    persona = dict(row.get("persona") or {})
    persona.setdefault("name", row.get("name"))
    return persona


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="compare a persona's descriptor shape with the unpatched browser")
    parser.add_argument("--name", default=None, help="stored persona (default: a generated one)")
    parser.add_argument("--chrome", default=None, help="browser binary")
    parser.add_argument("--headful", action="store_true", help="show the browser window")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    persona = _persona(args.name)
    try:
        rows = probe(persona, chrome=args.chrome, headless=not args.headful)
    except LaunchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    failed = [row for row in rows if not row["ok"]]
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
    else:
        print("%-44s %-34s %-34s %s" % ("DESCRIPTOR FACT", "STOCK", "PATCHED", "STATE"))
        for row in rows:
            print("%-44s %-34s %-34s %s" % (row["name"], row["expected"][:34],
                                            row["actual"][:34],
                                            "ok" if row["ok"] else "DIFFERS"))
        print()
        print("%d facts compared, %d match, %d differ"
              % (len(rows), len(rows) - len(failed), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
