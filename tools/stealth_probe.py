"""Audit a persona's fingerprint surface against the same browser unpatched.

Monkeypatching a native is detectable in principle, because overriding leaves a
trace in the object graph. Published collectors read those traces directly, and
the traps are specific:

* CreepJS's ``queryLies`` battery checks that a native keeps its own keys, that
  an accessor lives on the prototype rather than the instance, and that a
  function still stringifies as native.
* Its canvas module reads the same canvas twice, requires a cleared canvas to
  return all zeros, and compares a 2x2 low-entropy draw against a per-engine
  whitelist ("canvas masking detected").
* Its audio module renders the same graph twice, requires a silent graph to
  produce exact zeros, and checks the summed samples fall in the engine's range.
* Its worker module and fp-scanner's iframe checks compare ``navigator`` facts
  read in another realm with the same facts in the page.

Hardcoding what "native" looks like is a trap of its own: Blink gives WebIDL
operations an own ``prototype`` and an enumerable descriptor, which a V8 builtin
does not have. So every fact is measured twice in the same browser -- once with
the persona applied and once without -- and a row fails when the patch moved it.
Rows marked ``trap`` are self-consistency facts a real browser satisfies; a trap
that the stock browser also fails is reported but not blamed on the patch.

Each run is scored, saved under ``artifacts/stealth/`` and can be diffed against
the previous one, so a regression is a named row rather than a feeling.

Run from the repository root:

    python tools/stealth_probe.py
    python tools/stealth_probe.py --name chrome-windows-0000 --json
    python tools/stealth_probe.py --save artifacts/stealth --diff
"""

from __future__ import annotations

import argparse
import datetime as _dt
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

# Navigator facts compared across realms. These are the ones CreepJS's worker
# module and fp-scanner's iframe flags read.
REALM_FACTS = {
    "ua": "userAgent",
    "platform": "platform",
    "langs": "languages",
    "cores": "hardwareConcurrency",
    "mem": "deviceMemory",
    "webdriver": "webdriver",
    "brands": "userAgentData.brands",
    "uadPlatform": "userAgentData.platform",
}

PROBE_JS = r"""
(async () => {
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

  // Canvas: a repeated read must be identical, a cleared canvas must stay
  // transparent, and a 2x2 solid draw must keep the engine's own pixels.
  const hashBytes = (data) => {
    let h = 2166136261;
    for (let i = 0; i < data.length; i++) { h ^= data[i]; h = Math.imul(h, 16777619); }
    return h >>> 0;
  };
  const canvas = {};
  try {
    const big = document.createElement('canvas');
    big.width = 220; big.height = 60;
    const bctx = big.getContext('2d');
    bctx.textBaseline = 'top';
    bctx.font = '14px Arial';
    bctx.fillStyle = '#f60';
    bctx.fillRect(0, 0, 100, 20);
    bctx.fillStyle = '#069';
    bctx.fillText('Facet canvas probe', 4, 22);
    const first = bctx.getImageData(0, 0, 220, 60).data;
    const second = bctx.getImageData(0, 0, 220, 60).data;
    let pixelSum = 0;
    for (let i = 0; i < first.length; i += 4) pixelSum += first[i] + first[i + 1] + first[i + 2];
    canvas.pixelSum = pixelSum;
    canvas.hash = hashBytes(first);
    canvas.stable = hashBytes(first) === hashBytes(second);
    canvas.toDataURLStable = big.toDataURL() === big.toDataURL();

    const empty = document.createElement('canvas');
    empty.width = 8; empty.height = 8;
    const cleared = empty.getContext('2d').getImageData(0, 0, 8, 8).data;
    let nonZero = 0;
    for (let i = 0; i < cleared.length; i++) if (cleared[i] !== 0) nonZero++;
    canvas.clearedZeros = nonZero === 0;

    const small = document.createElement('canvas');
    small.width = 2; small.height = 2;
    const sctx = small.getContext('2d');
    sctx.fillStyle = '#abcdef';
    sctx.fillRect(0, 0, 2, 2);
    canvas.lowEntropy = Array.from(sctx.getImageData(0, 0, 2, 2).data).join(',');

    const pair = document.createElement('canvas');
    pair.width = 2; pair.height = 2;
    const pctx = pair.getContext('2d');
    pctx.fillStyle = '#ffffff';
    pctx.fillRect(0, 0, 2, 2);
    pctx.fillStyle = '#000000';
    pctx.fillRect(0, 0, 1, 1);
    canvas.lowEntropyPair = Array.from(pctx.getImageData(0, 0, 2, 2).data).join(',');
  } catch (e) {
    canvas.error = String(e);
  }

  // Audio: the same graph rendered twice must sum identically, and a silent
  // graph must render exact zeros.
  const audio = {};
  const renderGraph = async () => {
    const ctx = new OfflineAudioContext(1, 4096, 44100);
    const osc = ctx.createOscillator();
    osc.type = 'triangle';
    osc.frequency.value = 10000;
    const comp = ctx.createDynamicsCompressor();
    comp.threshold.value = -50;
    comp.knee.value = 40;
    comp.ratio.value = 12;
    comp.attack.value = 0;
    comp.release.value = 0.25;
    osc.connect(comp);
    comp.connect(ctx.destination);
    osc.start(0);
    const buffer = await ctx.startRendering();
    const data = buffer.getChannelData(0);
    let sum = 0;
    for (let i = 0; i < data.length; i++) sum += Math.abs(data[i]);
    return { buffer: buffer, sum: sum, length: data.length };
  };
  try {
    const one = await renderGraph();
    const two = await renderGraph();
    audio.sum = one.sum;
    audio.repeatStable = one.sum === two.sum;
    // getChannelData returns the same array on every call, and copyFromChannel
    // reads the same underlying samples, so a coherent patch keeps both true.
    const rendered = one.buffer.getChannelData(0);
    audio.identityStable = rendered === one.buffer.getChannelData(0);
    let sampleSum = 0;
    for (let i = 0; i < rendered.length; i++) sampleSum += Math.abs(rendered[i]);
    audio.sampleSum = sampleSum;
    const copy = new Float32Array(rendered.length);
    one.buffer.copyFromChannel(copy, 0);
    let copySum = 0;
    for (let i = 0; i < copy.length; i++) copySum += Math.abs(copy[i]);
    audio.copyMatches = Math.abs(copySum - sampleSum) <= 1e-6 * Math.max(1, sampleSum);
    const silentCtx = new OfflineAudioContext(1, 2048, 44100);
    const silentOsc = silentCtx.createOscillator();
    silentOsc.frequency.value = 0;
    silentOsc.connect(silentCtx.destination);
    silentOsc.start(0);
    const silent = await silentCtx.startRendering();
    const samples = silent.getChannelData(0);
    let maxAbs = 0;
    for (let i = 0; i < samples.length; i++) {
      const value = Math.abs(samples[i]);
      if (value > maxAbs) maxAbs = value;
    }
    audio.silenceMaxAbs = maxAbs;
    audio.silenceZeros = maxAbs === 0;
  } catch (e) {
    audio.error = String(e);
  }

  // Realms: a same-origin iframe and a worker must report the page's identity.
  const realm = {};
  const factsOf = (nav) => {
    const data = nav.userAgentData;
    return {
      ua: nav.userAgent,
      platform: nav.platform,
      langs: (nav.languages || []).join(','),
      cores: String(nav.hardwareConcurrency),
      mem: String(nav.deviceMemory),
      webdriver: String(nav.webdriver),
      brands: data ? data.brands.map((b) => b.brand + '/' + b.version).join(',') : 'none',
      uadPlatform: data ? data.platform : 'none'
    };
  };
  try {
    realm.page = factsOf(navigator);
    const frame = document.createElement('iframe');
    frame.style.display = 'none';
    frame.srcdoc = '<!doctype html><title>realm</title>';
    document.body.appendChild(frame);
    await new Promise((resolve) => {
      let done = false;
      const finish = () => { if (!done) { done = true; resolve(); } };
      frame.onload = finish;
      setTimeout(finish, 2000);
    });
    try {
      realm.iframe = factsOf(frame.contentWindow.navigator);
    } catch (e) {
      realm.iframeError = String(e);
    }
    frame.remove();
  } catch (e) {
    realm.iframeError = String(e);
  }
  try {
    const source = "self.onmessage = () => { const n = self.navigator;"
      + " const d = n.userAgentData;"
      + " self.postMessage({ua: n.userAgent, platform: n.platform,"
      + " langs: (n.languages || []).join(','), cores: String(n.hardwareConcurrency),"
      + " mem: String(n.deviceMemory), webdriver: String(n.webdriver),"
      + " brands: d ? d.brands.map((b) => b.brand + '/' + b.version).join(',') : 'none',"
      + " uadPlatform: d ? d.platform : 'none'}); };";
    const url = URL.createObjectURL(new Blob([source], { type: 'text/javascript' }));
    const worker = new Worker(url);
    realm.worker = await new Promise((resolve) => {
      let settled = false;
      const finish = (value) => { if (!settled) { settled = true; resolve(value); } };
      worker.onmessage = (event) => finish(event.data);
      worker.onerror = () => finish(null);
      setTimeout(() => finish(null), 2000);
      worker.postMessage('go');
    });
    worker.terminate();
    URL.revokeObjectURL(url);
  } catch (e) {
    realm.workerError = String(e);
  }

  return { methods, getters, canvas, audio, realm };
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
        raise LaunchError("the probe returned no measurement data")
    return data


def _row(identifier: str, group: str, expected: Any, actual: Any, ok: bool,
         kind: str = "parity", note: str = "") -> Dict[str, Any]:
    row = {
        "id": identifier,
        "group": group,
        "kind": kind,
        "expected": str(expected),
        "actual": str(actual),
        "ok": bool(ok),
    }
    if note:
        row["note"] = note
    return row


def _trap(identifier: str, group: str, key: str, stock: Dict[str, Any],
          patched: Dict[str, Any]) -> Dict[str, Any]:
    """A self-consistency fact a real browser satisfies.

    A trap the stock browser also fails is not attributable to the patch, so it
    is reported as passing with a note instead of as a regression.
    """
    stock_ok = bool(stock.get(key))
    patched_ok = bool(patched.get(key))
    note = ""
    if not stock_ok:
        note = "stock browser fails this too; not attributable to the patch"
    if "error" in patched:
        note = patched["error"]
    return _row(identifier, group, "pass", "pass" if patched_ok else "fail",
                patched_ok or not stock_ok, kind="trap", note=note)


def _compare(stock: Dict[str, Any], patched: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []

    for kind, facts in (("methods", METHOD_FACTS), ("getters", GETTER_FACTS)):
        group = "shape"
        baseline = {entry["label"]: entry for entry in stock.get(kind) or []}
        for entry in patched.get(kind) or []:
            reference = baseline.get(entry["label"])
            if reference is None:
                continue
            for fact in facts:
                expected = str(reference.get(fact))
                actual = str(entry.get(fact))
                rows.append(_row("%s %s" % (entry["label"], fact), group, expected,
                                 actual, expected == actual))

    stock_canvas = stock.get("canvas") or {}
    patched_canvas = patched.get("canvas") or {}
    if "lowEntropy" in stock_canvas and "lowEntropy" in patched_canvas:
        rows.append(_row("canvas.low_entropy_pixels", "canvas",
                         stock_canvas["lowEntropy"], patched_canvas["lowEntropy"],
                         stock_canvas["lowEntropy"] == patched_canvas["lowEntropy"],
                         note="a 2x2 solid draw must keep the engine's own pixels"))
    if "lowEntropyPair" in stock_canvas and "lowEntropyPair" in patched_canvas:
        rows.append(_row("canvas.low_entropy_two_colours", "canvas",
                         stock_canvas["lowEntropyPair"], patched_canvas["lowEntropyPair"],
                         stock_canvas["lowEntropyPair"] == patched_canvas["lowEntropyPair"],
                         note="a two-colour 2x2 draw carries no entropy to protect"))
    if "pixelSum" in stock_canvas and "pixelSum" in patched_canvas:
        delta = abs(float(patched_canvas["pixelSum"]) - float(stock_canvas["pixelSum"]))
        rows.append(_row("canvas.content_is_noised", "canvas", "differs from stock",
                         "delta %.0f" % delta, delta >= 10, kind="behaviour",
                         note="a content draw must carry the persona's canvas seed; "
                              "a delta of 0 means the noise never ran"))
    rows.append(_trap("canvas.repeat_read_stable", "canvas", "stable",
                      stock_canvas, patched_canvas))
    rows.append(_trap("canvas.toDataURL_stable", "canvas", "toDataURLStable",
                      stock_canvas, patched_canvas))
    rows.append(_trap("canvas.cleared_canvas_transparent", "canvas", "clearedZeros",
                      stock_canvas, patched_canvas))

    stock_audio = stock.get("audio") or {}
    patched_audio = patched.get("audio") or {}
    rows.append(_trap("audio.repeat_render_stable", "audio", "repeatStable",
                      stock_audio, patched_audio))
    if "sum" in stock_audio and "sum" in patched_audio:
        delta = abs(float(patched_audio["sum"]) - float(stock_audio["sum"]))
        rows.append(_row("audio.rendered_is_noised", "audio", "differs from stock",
                         "delta %.2e" % delta, delta > 1e-6, kind="behaviour",
                         note="the rendered graph must carry the persona's audio seed; "
                              "a delta of 0 means the noise never reached the buffer"))
    rows.append(_trap("audio.getChannelData_identity", "audio", "identityStable",
                      stock_audio, patched_audio))
    rows.append(_trap("audio.copyFromChannel_agrees", "audio", "copyMatches",
                      stock_audio, patched_audio))
    rows.append(_trap("audio.silence_is_silent", "audio", "silenceZeros",
                      stock_audio, patched_audio))

    stock_realm = stock.get("realm") or {}
    patched_realm = patched.get("realm") or {}
    page = patched_realm.get("page") or {}
    for realm in ("iframe", "worker"):
        facts = patched_realm.get(realm)
        baseline = stock_realm.get(realm)
        if not isinstance(facts, dict):
            rows.append(_row("realm.%s.present" % realm, "realm", "readable",
                             patched_realm.get(realm + "Error", "missing"), False))
            continue
        for key in REALM_FACTS:
            expected = page.get(key)
            actual = facts.get(key)
            note = ""
            if isinstance(baseline, dict) and baseline.get(key) != (stock_realm.get("page") or {}).get(key):
                note = "stock browser disagrees across realms too; not attributable"
            rows.append(_row("realm.%s.%s" % (realm, key), "realm", expected, actual,
                             str(expected) == str(actual), note=note))
    return rows


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Score a run: overall percentage per group, plus the failed rows."""
    groups: Dict[str, Dict[str, int]] = {}
    for row in rows:
        bucket = groups.setdefault(row["group"], {"checks": 0, "passed": 0, "failed": 0})
        bucket["checks"] += 1
        if row["ok"]:
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1
    checks = len(rows)
    passed = sum(1 for row in rows if row["ok"])
    for bucket in groups.values():
        bucket["score"] = round(100.0 * bucket["passed"] / bucket["checks"], 1) if bucket["checks"] else 100.0
    return {
        "score": round(100.0 * passed / checks, 1) if checks else 100.0,
        "total": checks,
        "passed": passed,
        "failed": checks - passed,
        "groups": groups,
    }


def diff_runs(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """Name the rows that broke or were fixed between two saved runs."""
    def index(run: Dict[str, Any]) -> Dict[str, bool]:
        return {row["id"]: bool(row["ok"]) for row in run.get("checks") or []}

    old, new = index(before), index(after)
    regressions = sorted(name for name, ok in new.items() if not ok and old.get(name, True))
    fixes = sorted(name for name, ok in new.items() if ok and old.get(name) is False)
    added = sorted(name for name in new if name not in old)
    removed = sorted(name for name in old if name not in new)
    return {
        "regressions": regressions,
        "fixes": fixes,
        "added": added,
        "removed": removed,
        "score_before": before.get("score"),
        "score_after": after.get("score"),
        "score_delta": round(float(after.get("score") or 0.0) - float(before.get("score") or 0.0), 1),
    }


def measure_pair(persona: Dict[str, Any], chrome: Optional[str] = None,
                 headless: bool = True) -> tuple:
    """Measure the stock browser and the patched one, in that order."""
    stock = _measure(persona, False, chrome, headless)
    patched = _measure(persona, True, chrome, headless)
    return stock, patched


def probe(persona: Dict[str, Any], chrome: Optional[str] = None,
          headless: bool = True) -> List[Dict[str, Any]]:
    """Compare patched facts against the same browser's stock facts."""
    stock, patched = measure_pair(persona, chrome=chrome, headless=headless)
    return _compare(stock, patched)


def run(persona: Dict[str, Any], chrome: Optional[str] = None,
        headless: bool = True) -> Dict[str, Any]:
    """Probe, score, and return a record that can be saved and diffed."""
    stock, patched = measure_pair(persona, chrome=chrome, headless=headless)
    rows = _compare(stock, patched)
    report = {
        "checks": rows,
        "persona": persona.get("name"),
        "when": _now(),
        "measurements": {"stock": stock, "patched": patched},
    }
    report.update(summarise(rows))
    return report


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def save(report: Dict[str, Any], directory: Path) -> Dict[str, str]:
    """Write the latest run and a timestamped copy in a history directory."""
    directory.mkdir(parents=True, exist_ok=True)
    history = directory / "runs"
    history.mkdir(exist_ok=True)
    stamp = (report.get("when") or _now()).replace(":", "").replace("+0000", "Z")
    serialised = json.dumps(report, indent=2, sort_keys=True)
    latest = directory / "latest.json"
    dated = history / ("%s.json" % stamp)
    latest.write_text(serialised + "\n", encoding="utf-8")
    dated.write_text(serialised + "\n", encoding="utf-8")
    return {"latest": str(latest), "run": str(dated)}


def _history(directory: Path) -> List[Dict[str, Any]]:
    runs = sorted((directory / "runs").glob("*.json"))
    reports = []
    for path in runs:
        try:
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return reports


def _persona(name: Optional[str]) -> Dict[str, Any]:
    if not name:
        return gen(random.Random(3), "chrome", "windows")
    row = store.get(name)
    if row is None:
        raise SystemExit("no profile named %r; run `fps list`" % name)
    persona = dict(row.get("persona") or {})
    persona.setdefault("name", row.get("name"))
    return persona


def _print_report(report: Dict[str, Any]) -> None:
    print("%-34s %-30s %-30s %s" % ("CHECK", "STOCK / EXPECTED", "PATCHED", "STATE"))
    for row in report["checks"]:
        print("%-34s %-30s %-30s %s"
              % (row["id"], row["expected"][:30], row["actual"][:30],
                 "ok" if row["ok"] else "DIFFERS"))
    print()
    for group, bucket in sorted(report["groups"].items()):
        print("%-10s %5.1f%%  %d/%d" % (group, bucket["score"], bucket["passed"], bucket["checks"]))
    print()
    print("score %.1f  (%d checks, %d failed)" % (report["score"], report["total"], report["failed"]))
    for row in report["checks"]:
        if not row["ok"] and row.get("note"):
            print("  %s: %s" % (row["id"], row["note"]))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="score a persona's fingerprint surface against the unpatched browser")
    parser.add_argument("--name", default=None, help="stored persona (default: a generated one)")
    parser.add_argument("--chrome", default=None, help="browser binary")
    parser.add_argument("--headful", action="store_true", help="show the browser window")
    parser.add_argument("--json", action="store_true", help="print the whole record")
    parser.add_argument("--save", nargs="?", const="artifacts/stealth", default=None,
                        help="directory for the latest run and its history")
    parser.add_argument("--diff", action="store_true",
                        help="compare with the previous saved run")
    args = parser.parse_args(argv)

    persona = _persona(args.name)
    try:
        report = run(persona, chrome=args.chrome, headless=not args.headful)
    except LaunchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    previous = None
    if args.save:
        directory = Path(args.save)
        if args.diff:
            history = _history(directory)
            if len(history) >= 2:
                previous = history[-1]
        paths = save(report, directory)
        report["saved"] = paths

    change = None
    if args.diff:
        if previous is None:
            print("no earlier run to compare against; this run is the baseline", file=sys.stderr)
        else:
            change = diff_runs(previous, report)
            report["diff"] = change

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_report(report)
        if change:
            print()
            print("against the previous run: %+.1f points" % change["score_delta"])
            for name in change["regressions"]:
                print("  regressed: %s" % name)
            for name in change["fixes"]:
                print("  fixed:     %s" % name)

    failed = [row for row in report["checks"] if not row["ok"]]
    if change and change["regressions"]:
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
