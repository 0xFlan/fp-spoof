"""Prove that one persona survives every JavaScript context a page can inspect.

The ordinary ``fps verify`` probe reads the top frame only.  This probe loads
the same patch through the CDP launcher and compares the top frame, same-origin
and cross-origin frames, ``about:blank``/``srcdoc`` frames, a dedicated worker,
a shared worker, and a module worker.  It also reads the request headers the
browser actually sent, so a JS-only match cannot hide a header mismatch, and
the plugin family with the ``pdfViewerEnabled`` flag, which FP-Inconsistent
(ACM IMC 2025) found among the most discriminative attributes.

Workers cannot receive content scripts.  ``patch.js`` therefore wraps the
page's ``Worker`` and ``SharedWorker`` constructors and starts a small bootstrap
inside each worker before importing the original script.  This probe is the
regression that proves that bootstrap is doing its job.
"""

from __future__ import annotations

import http.server
import json
import random
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fpr.fingerprint import gen
from launcher.launch import LaunchError, chrome_path, launch

UTC = timezone.utc
PROBE_DATE = datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC)
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _offset_minutes(moment: datetime, zone: str) -> Optional[int]:
    try:
        local = moment.astimezone(ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError):
        return None
    delta = local.utcoffset()
    if delta is None:
        return None
    return int(delta.total_seconds() // 60)


def _offset_text(minutes: int) -> str:
    sign = "-" if minutes < 0 else "+"
    absolute = abs(minutes)
    return "%s%02d%02d" % (sign, absolute // 60, absolute % 60)


def pick_persona(browser: str = "chrome", platform: str = "windows", start: int = 1) -> Tuple[Dict[str, Any], int]:
    """Generate a persona whose zone offset differs from the host's.

    A persona in the host's own timezone cannot expose a host-timezone leak, so
    the probe deliberately avoids those seeds.  The caller still receives the
    seed in the report and can reproduce the exact persona.
    """
    host_offset = int(PROBE_DATE.astimezone().utcoffset().total_seconds() // 60)
    for seed in range(start, start + 500):
        persona = gen(random.Random(seed), browser, platform)
        offset = _offset_minutes(PROBE_DATE, persona.get("timezone"))
        if offset is not None and offset != host_offset:
            return persona, seed
    return gen(random.Random(start), browser, platform), start


OBSERVE_JS = r"""
async function (label) {
  function hashString(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  const canvas = document.createElement('canvas');
  canvas.width = 32; canvas.height = 32;
  const context = canvas.getContext('2d');
  context.fillStyle = '#123456';
  context.fillRect(0, 0, 32, 32);
  let canvasHash = null;
  try {
    canvasHash = hashString(String.fromCharCode.apply(null, context.getImageData(0, 0, 32, 32).data));
  } catch (e) { canvasHash = null; }

  let audioSupported = false;
  let audioHash = null;
  try {
    const audio = new OfflineAudioContext(1, 128, 44100);
    const analyser = audio.createAnalyser();
    analyser.fftSize = 256;
    const bytes = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(bytes);
    audioSupported = true;
    audioHash = hashString(Array.prototype.join.call(bytes, ','));
  } catch (e) { audioSupported = false; }

  const uad = navigator.userAgentData || null;
  let nativeOk = false;
  try {
    let proto = Object.getPrototypeOf(navigator);
    let desc = null;
    while (proto && !desc) {
      desc = Object.getOwnPropertyDescriptor(proto, 'userAgent');
      if (!desc) proto = Object.getPrototypeOf(proto);
    }
    nativeOk = !!desc && !!desc.get && /\[native code\]/.test(Function.prototype.toString.call(desc.get));
  } catch (e) { nativeOk = false; }

  let wire = {};
  try {
    const response = await fetch('/headers?ctx=' + encodeURIComponent(label), {cache: 'no-store'});
    wire = await response.json();
  } catch (e) { wire = {error: String(e)}; }

  const date = new Date('2024-01-15T12:00:00Z');
  return {
    label: label,
    ua: navigator.userAgent,
    platform: navigator.platform,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemory: navigator.deviceMemory === undefined ? null : navigator.deviceMemory,
    languages: (navigator.languages || []).join(','),
    maxTouchPoints: navigator.maxTouchPoints,
    webdriver: navigator.webdriver,
    uadPlatform: uad ? uad.platform : null,
    uadMobile: uad ? !!uad.mobile : null,
    uadBrands: uad ? uad.brands.map((brand) => brand.brand + '/' + brand.version).join(',') : null,
    screenW: screen.width,
    screenH: screen.height,
    availW: screen.availWidth,
    availH: screen.availHeight,
    dpr: window.devicePixelRatio,
    innerW: window.innerWidth,
    innerH: window.innerHeight,
    outerW: window.outerWidth,
    outerH: window.outerHeight,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    dateString: date.toString(),
    dateOnly: date.toDateString(),
    timeOnly: date.toTimeString(),
    tzOffset: date.getTimezoneOffset(),
    dateYear: date.getFullYear(),
    dateMonth: date.getMonth() + 1,
    dateDay: date.getDate(),
    dateHour: date.getHours(),
    dateDayOfWeek: date.getDay(),
    intlZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    nativeToString: nativeOk,
    canvasHash: canvasHash,
    audioSupported: audioSupported,
    audioHash: audioHash,
    pluginCount: (navigator.plugins || []).length,
    pluginNames: Array.prototype.map.call(navigator.plugins || [], function (item) {
      return item.name;
    }).join(','),
    pdfViewerEnabled: !!navigator.pdfViewerEnabled,
    earlyUa: typeof window.__EARLY_UA__ === 'string' ? window.__EARLY_UA__ : null,
    headers: wire
  };
}
"""

TOP_PAGE = """<!doctype html><html><head><meta charset='utf-8'>
<script>window.__EARLY_UA__ = navigator.userAgent;</script>
<script>
window.__OBSERVE_SOURCE__ = __OBSERVE_JSON__;
window.__observe = __OBSERVE_FN__;
</script>
<title>Facet cross-context probe</title></head><body></body></html>"""

FRAME_PAGE = """<!doctype html><html><head><meta charset='utf-8'>
<script>window.__EARLY_UA__ = navigator.userAgent;</script>
<script>
window.__OBSERVE_SOURCE__ = __OBSERVE_JSON__;
window.__observe = __OBSERVE_FN__;
if (__AUTO__) {
  window.__observe('cross').then(function (value) {
    parent.postMessage({ctx: 'cross', value: value}, '*');
  }).catch(function (error) {
    parent.postMessage({ctx: 'cross', error: String(error)}, '*');
  });
}
</script>
<title>Facet cross-context frame</title></head><body>frame</body></html>"""

RUN_JS = r"""
async function (crossBase) {
  const results = {};
  const timeout = (ms, message) => new Promise((_, reject) => setTimeout(() => reject(new Error(message)), ms));
  const addFrame = (src, srcdoc) => new Promise((resolve, reject) => {
    const frame = document.createElement('iframe');
    frame.style.display = 'none';
    if (srcdoc !== null) frame.srcdoc = srcdoc;
    else frame.src = src;
    const timer = setTimeout(() => reject(new Error('frame timeout: ' + (src || 'srcdoc'))), 10000);
    frame.onload = () => { clearTimeout(timer); setTimeout(() => resolve(frame), 250); };
    frame.onerror = () => { clearTimeout(timer); reject(new Error('frame load failed: ' + (src || 'srcdoc'))); };
    document.body.appendChild(frame);
  });
  const evalFrame = (frame, label) => frame.contentWindow.eval(
    '(' + window.__OBSERVE_SOURCE__ + ')(' + JSON.stringify(label) + ')'
  );
  const capture = async (name, work) => {
    try { results[name] = await work(); }
    catch (e) { results[name] = {label: name, error: String(e)}; }
  };

  await capture('top', () => window.__observe('top'));

  let same = null;
  try { same = await addFrame('/frame', null); } catch (e) { results.same = {label: 'same', error: String(e)}; }
  if (same) await capture('same', () => evalFrame(same, 'same'));

  let resolveCross;
  let rejectCross;
  const crossPromise = new Promise((resolve, reject) => { resolveCross = resolve; rejectCross = reject; });
  const onCross = (event) => {
    if (event.data && event.data.ctx === 'cross') {
      if (event.data.error) rejectCross(new Error(event.data.error));
      else resolveCross(event.data.value);
    }
  };
  window.addEventListener('message', onCross);
  try {
    await addFrame(crossBase + '/frame?auto=1', null);
    await capture('cross', () => Promise.race([crossPromise, timeout(10000, 'cross frame message timeout')]));
  } catch (e) { results.cross = {label: 'cross', error: String(e)}; }

  let blank = null;
  try { blank = await addFrame('about:blank', null); } catch (e) { results.blank = {label: 'blank', error: String(e)}; }
  if (blank) await capture('blank', () => evalFrame(blank, 'blank'));

  let srcdoc = null;
  try { srcdoc = await addFrame(null, '<!doctype html><html><body>srcdoc</body></html>'); }
  catch (e) { results.srcdoc = {label: 'srcdoc', error: String(e)}; }
  if (srcdoc) await capture('srcdoc', () => evalFrame(srcdoc, 'srcdoc'));

  const runWorker = (url, type, shared) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('worker timeout: ' + url)), 12000);
    const finish = (value) => { clearTimeout(timer); resolve(value); };
    const fail = (error) => { clearTimeout(timer); reject(error); };
    try {
      if (shared) {
        const worker = new SharedWorker(url);
        worker.port.onmessage = (event) => finish(event.data);
        worker.port.onerror = (event) => fail(new Error('shared worker error'));
        worker.port.start();
        worker.port.postMessage('go');
      } else {
        const worker = new Worker(url, type ? {type: type} : undefined);
        worker.onmessage = (event) => finish(event.data);
        worker.onerror = (event) => fail(new Error('worker error: ' + (event.message || 'unknown') +
          ' @ ' + (event.filename || '?') + ':' + (event.lineno || '?') + ':' + (event.colno || '?')));
        worker.postMessage('go');
      }
    } catch (e) { fail(e); }
  });

  await capture('worker', () => runWorker('/worker.js', null, false));
  await capture('shared', () => runWorker('/shared-worker.js', null, true));
  window.removeEventListener('message', onCross);
  return results;
}
"""

OBSERVE_WORKER = r"""
async function observeWorker(label) {
  function hashString(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  let canvasHash = null;
  try {
    const canvas = new OffscreenCanvas(32, 32);
    const context = canvas.getContext('2d');
    context.fillStyle = '#123456';
    context.fillRect(0, 0, 32, 32);
    canvasHash = hashString(String.fromCharCode.apply(null, context.getImageData(0, 0, 32, 32).data));
  } catch (e) { canvasHash = null; }

  const uad = navigator.userAgentData || null;
  let nativeOk = false;
  try {
    let proto = Object.getPrototypeOf(navigator);
    let desc = null;
    while (proto && !desc) {
      desc = Object.getOwnPropertyDescriptor(proto, 'userAgent');
      if (!desc) proto = Object.getPrototypeOf(proto);
    }
    nativeOk = !!desc && !!desc.get && /\[native code\]/.test(Function.prototype.toString.call(desc.get));
  } catch (e) { nativeOk = false; }

  let wire = {};
  try {
    const base = self.location.origin || self.location.href;
    const response = await fetch(new URL('/headers?ctx=' + encodeURIComponent(label), base).href, {cache: 'no-store'});
    wire = await response.json();
  } catch (e) { wire = {error: String(e)}; }

  const date = new Date('2024-01-15T12:00:00Z');
  return {
    label: label,
    ua: navigator.userAgent,
    platform: navigator.platform,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemory: navigator.deviceMemory === undefined ? null : navigator.deviceMemory,
    languages: (navigator.languages || []).join(','),
    maxTouchPoints: navigator.maxTouchPoints,
    webdriver: navigator.webdriver,
    uadPlatform: uad ? uad.platform : null,
    uadMobile: uad ? !!uad.mobile : null,
    uadBrands: uad ? uad.brands.map((brand) => brand.brand + '/' + brand.version).join(',') : null,
    screenW: null,
    screenH: null,
    availW: null,
    availH: null,
    dpr: null,
    innerW: null,
    innerH: null,
    outerW: null,
    outerH: null,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    dateString: date.toString(),
    dateOnly: date.toDateString(),
    timeOnly: date.toTimeString(),
    tzOffset: date.getTimezoneOffset(),
    dateYear: date.getFullYear(),
    dateMonth: date.getMonth() + 1,
    dateDay: date.getDate(),
    dateHour: date.getHours(),
    dateDayOfWeek: date.getDay(),
    intlZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    nativeToString: nativeOk,
    canvasHash: canvasHash,
    audioSupported: false,
    audioHash: null,
    // A worker has no plugin array, so these stay unmeasured there and the
    // comparison skips them rather than reporting a false mismatch.
    pluginCount: null,
    pluginNames: null,
    pdfViewerEnabled: null,
    earlyUa: self.__EARLY_WORKER_UA__ || null,
    headers: wire
  };
}
"""

WORKER_JS = OBSERVE_WORKER + """
self.__EARLY_WORKER_UA__ = navigator.userAgent;
self.onmessage = function () {
  observeWorker('worker').then(function (value) { self.postMessage(value); })
    .catch(function (error) { self.postMessage({label: 'worker', error: String(error)}); });
};
"""

SHARED_WORKER_JS = OBSERVE_WORKER + """
self.__EARLY_WORKER_UA__ = navigator.userAgent;
self.onconnect = function (event) {
  const port = event.ports[0];
  port.onmessage = function () {
    observeWorker('shared').then(function (value) { port.postMessage(value); })
      .catch(function (error) { port.postMessage({label: 'shared', error: String(error)}); });
  };
  port.start();
};
"""

MODULE_WORKER_JS = OBSERVE_WORKER + """
self.__EARLY_WORKER_UA__ = navigator.userAgent;
self.onmessage = function () {
  observeWorker('module').then(function (value) { self.postMessage(value); })
    .catch(function (error) { self.postMessage({label: 'module', error: String(error)}); });
};
"""


def _top_page() -> bytes:
    return TOP_PAGE.replace("__OBSERVE_JSON__", json.dumps(OBSERVE_JS)).replace(
        "__OBSERVE_FN__", OBSERVE_JS
    ).encode("utf-8")


def _frame_page(auto: bool) -> bytes:
    return FRAME_PAGE.replace("__OBSERVE_JSON__", json.dumps(OBSERVE_JS)).replace(
        "__OBSERVE_FN__", OBSERVE_JS
    ).replace("__AUTO__", "true" if auto else "false").encode("utf-8")


class ContextServer:
    """Local origin serving frames, workers, and the header capture route."""

    def __init__(self, top: bool) -> None:
        self.top = top
        self.headers: Dict[str, Dict[str, str]] = {}
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                parsed = urlparse(self.path)
                if parsed.path == "/headers":
                    query = parse_qs(parsed.query)
                    name = (query.get("ctx") or ["unknown"])[0]
                    with outer._lock:
                        outer.headers[name] = {k.lower(): v for k, v in self.headers.items()}
                    body = json.dumps(outer.headers[name]).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/frame":
                    body = _frame_page("auto=1" in parsed.query)
                elif parsed.path == "/worker.js":
                    body = WORKER_JS.encode("utf-8")
                elif parsed.path == "/shared-worker.js":
                    body = SHARED_WORKER_JS.encode("utf-8")
                elif parsed.path == "/module-worker.js":
                    body = MODULE_WORKER_JS.encode("utf-8")
                else:
                    body = _top_page() if outer.top else _frame_page(False)
                content_type = "application/javascript; charset=utf-8" if parsed.path.endswith(".js") else "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> "ContextServer":
        # Not an assert: `python -O` would strip it and leave an AttributeError.
        if self._thread is None:
            raise LaunchError("the context probe server has no thread")
        self._thread.start()
        return self

    @property
    def url(self) -> str:
        if self._httpd is None:
            raise LaunchError("the context probe server is not running")
        host, port = self._httpd.server_address[:2]
        return "http://%s:%d" % (host, port)

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


def _date_expectation(zone: str) -> Optional[Dict[str, Any]]:
    offset = _offset_minutes(PROBE_DATE, zone)
    if offset is None:
        return None
    local = PROBE_DATE.astimezone(ZoneInfo(zone))
    date_only = "%s %s %02d %d" % (
        WEEKDAYS[local.weekday()], MONTHS[local.month - 1], local.day, local.year
    )
    time_prefix = "%02d:%02d:%02d GMT%s" % (
        local.hour, local.minute, local.second, _offset_text(offset)
    )
    return {
        "dateOnly": date_only,
        "timePrefix": time_prefix,
        "datePrefix": date_only + " " + time_prefix,
        "tzOffset": -offset,
        "dateYear": local.year,
        "dateMonth": local.month,
        "dateDay": local.day,
        "dateHour": local.hour,
        "dateDayOfWeek": (local.weekday() + 1) % 7,
        "intlZone": zone,
    }


def expected_values(persona: Dict[str, Any]) -> Dict[str, Any]:
    date = _date_expectation(str(persona.get("timezone") or "UTC"))
    if date is None:
        raise ValueError("unknown persona timezone: %r" % persona.get("timezone"))
    uad = persona.get("userAgentData") or {}
    platform_name = {"windows": "Windows", "mac": "macOS", "linux": "Linux", "ios": "iOS"}.get(
        str(persona.get("platform")), "Windows"
    )
    brands = ["%s/%s" % (item.get("brand"), item.get("version")) for item in uad.get("brands") or []]
    # A persona whose engine implements no client hints expects none, in the
    # header and in JavaScript, so the rows compare absence as a value.
    sends = str(persona.get("browser")) in ("chrome", "edge")
    return {
        "ua": persona.get("ua"),
        "platform": persona.get("platformKey"),
        "hardwareConcurrency": persona.get("hardwareConcurrency"),
        "deviceMemory": persona.get("deviceMemory"),
        "languages": ",".join(persona.get("languagesZ") or []),
        "maxTouchPoints": persona.get("maxTouchPoints") or 0,
        "pluginCount": len(persona.get("plugins") or []),
        "pluginNames": list(persona.get("plugins") or []),
        "pdfViewerEnabled": bool(persona.get("plugins")),
        "webdriver": False,
        "uadPlatform": platform_name if sends else None,
        "uadMobile": bool(uad.get("mobile")) if sends else None,
        "uadBrands": brands if sends else [],
        "screenW": persona.get("screenX"),
        "screenH": persona.get("screenY"),
        "availW": persona.get("availX"),
        "availH": persona.get("availY"),
        "dpr": persona.get("pixelRatio"),
        "innerW": persona.get("screenX"),
        "innerH": persona.get("screenY"),
        "outerW": persona.get("screenX"),
        "outerH": persona.get("screenY"),
        "timezone": persona.get("timezone"),
        "dateOnly": date["dateOnly"],
        "timePrefix": date["timePrefix"],
        "datePrefix": date["datePrefix"],
        "tzOffset": date["tzOffset"],
        "dateYear": date["dateYear"],
        "dateMonth": date["dateMonth"],
        "dateDay": date["dateDay"],
        "dateHour": date["dateHour"],
        "dateDayOfWeek": date["dateDayOfWeek"],
        "intlZone": date["intlZone"],
        "nativeToString": True,
        "headerUa": persona.get("ua"),
        "headerPlatform": ('"%s"' % platform_name) if sends else None,
        "headerMobile": ("?1" if uad.get("mobile") else "?0") if sends else None,
        "headerBrands": brands if sends else [],
    }


def _same_value(expected: Any, observed: Any) -> bool:
    if isinstance(expected, bool) or isinstance(observed, bool):
        return bool(expected) == bool(observed)
    if isinstance(expected, (int, float)) and isinstance(observed, (int, float)):
        return float(expected) == float(observed)
    return str(expected) == str(observed)


def _context_rows(name: str, context: Dict[str, Any], expected: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not isinstance(context, dict) or "error" in context:
        rows.append({"context": name, "field": "context", "expected": "observable", "observed": context.get("error") if isinstance(context, dict) else context, "ok": False})
        return rows

    fields = [
        ("ua", "ua"), ("platform", "platform"), ("hardwareConcurrency", "hardwareConcurrency"),
        ("deviceMemory", "deviceMemory"), ("languages", "languages"),
        ("maxTouchPoints", "maxTouchPoints"), ("webdriver", "webdriver"),
        ("uadPlatform", "uadPlatform"), ("uadMobile", "uadMobile"),
        ("timezone", "timezone"), ("dateOnly", "dateOnly"), ("tzOffset", "tzOffset"),
        ("dateYear", "dateYear"), ("dateMonth", "dateMonth"), ("dateDay", "dateDay"),
        ("dateHour", "dateHour"), ("dateDayOfWeek", "dateDayOfWeek"),
        ("intlZone", "intlZone"), ("nativeToString", "nativeToString"),
    ]
    for field, expected_name in fields:
        value = context.get(field)
        want = expected.get(expected_name)
        rows.append({"context": name, "field": field, "expected": want, "observed": value,
                     "ok": _same_value(want, value)})

    if context.get("screenW") is not None:
        for field in ("screenW", "screenH", "availW", "availH", "dpr"):
            want = expected.get(field)
            value = context.get(field)
            rows.append({"context": name, "field": field, "expected": want, "observed": value,
                         "ok": _same_value(want, value)})

    if name == "top":
        for field in ("innerW", "innerH", "outerW", "outerH"):
            want = expected.get(field)
            value = context.get(field)
            rows.append({"context": name, "field": "viewport:" + field, "expected": want,
                         "observed": value, "ok": _same_value(want, value)})

    for field in ("dateString", "timeOnly"):
        value = str(context.get(field) or "")
        want = expected.get("datePrefix" if field == "dateString" else "timePrefix")
        rows.append({"context": name, "field": field, "expected": want + ("..." if field == "dateString" else "..."), "observed": value,
                     "ok": value.startswith(want)})

    if context.get("pluginCount") is not None:
        # The plugin family is the content script's replacement, not the
        # engine's reading, so a page that reads it must see the persona's
        # list. FP-Inconsistent (ACM IMC 2025) found plugin count and PDF
        # viewer support discriminative for exactly this reason.
        rows.append({"context": name, "field": "pluginCount",
                     "expected": expected.get("pluginCount"),
                     "observed": context.get("pluginCount"),
                     "ok": _same_value(expected.get("pluginCount"), context.get("pluginCount"))})
        observed_names = str(context.get("pluginNames") or "")
        wanted_names = expected.get("pluginNames") or []
        rows.append({"context": name, "field": "pluginNames",
                     "expected": ", ".join(wanted_names), "observed": observed_names,
                     "ok": all(item in observed_names for item in wanted_names)})
        rows.append({"context": name, "field": "pdfViewerEnabled",
                     "expected": expected.get("pdfViewerEnabled"),
                     "observed": context.get("pdfViewerEnabled"),
                     "ok": _same_value(expected.get("pdfViewerEnabled"),
                                       context.get("pdfViewerEnabled"))})

    brands = context.get("uadBrands") or ""
    wanted_brands = expected.get("uadBrands") or []
    # An empty expectation is satisfied only by an absent reading: a brand list
    # left over from this Chrome is the leak, not a match.
    brand_ok = (all(brand in brands for brand in wanted_brands) if wanted_brands
                else brands == "")
    rows.append({"context": name, "field": "uadBrands", "expected": ",".join(wanted_brands),
                 "observed": brands, "ok": brand_ok})

    headers = context.get("headers") or {}
    header_ua = headers.get("user-agent")
    rows.append({"context": name, "field": "header:user-agent", "expected": expected.get("headerUa"),
                 "observed": header_ua, "ok": _same_value(expected.get("headerUa"), header_ua)})
    header_platform = headers.get("sec-ch-ua-platform")
    rows.append({"context": name, "field": "header:sec-ch-ua-platform", "expected": expected.get("headerPlatform"),
                 "observed": header_platform, "ok": _same_value(expected.get("headerPlatform"), header_platform)})
    header_mobile = headers.get("sec-ch-ua-mobile")
    rows.append({"context": name, "field": "header:sec-ch-ua-mobile", "expected": expected.get("headerMobile"),
                 "observed": header_mobile, "ok": _same_value(expected.get("headerMobile"), header_mobile)})
    header_brands = headers.get("sec-ch-ua") or ""
    wanted_header_brands = expected.get("headerBrands") or []
    rows.append({"context": name, "field": "header:sec-ch-ua",
                 "expected": "contains all persona brands" if wanted_header_brands else "absent",
                 "observed": header_brands,
                 "ok": (all(brand.split("/")[0] in header_brands for brand in wanted_header_brands)
                        if wanted_header_brands else header_brands == "")})
    accept_language = headers.get("accept-language")
    language = (expected.get("languages") or "").split(",")[0]
    rows.append({"context": name, "field": "header:accept-language", "expected": language,
                 "observed": accept_language, "ok": bool(accept_language and accept_language.startswith(language))})

    if context.get("earlyUa") is not None:
        rows.append({"context": name, "field": "earlyUa", "expected": expected.get("ua"),
                     "observed": context.get("earlyUa"), "ok": _same_value(expected.get("ua"), context.get("earlyUa"))})
    return rows


def audit_contexts(contexts: Dict[str, Any], expected: Dict[str, Any]) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    for name in ("top", "same", "cross", "blank", "srcdoc", "worker", "shared"):
        context = contexts.get(name)
        if context is None:
            rows.append({"context": name, "field": "context", "expected": "present", "observed": "missing", "ok": False})
            continue
        rows.extend(_context_rows(name, context, expected))

    baseline = contexts.get("top") or {}
    if not isinstance(baseline, dict) or "error" in baseline:
        rows.append({"context": "top", "field": "baseline canvas", "expected": "present", "observed": "missing", "ok": False})
    else:
        for name in ("same", "cross", "blank", "srcdoc", "worker", "shared"):
            context = contexts.get(name)
            if isinstance(context, dict) and "error" not in context:
                rows.append({"context": name, "field": "canvasHash", "expected": baseline.get("canvasHash"),
                             "observed": context.get("canvasHash"),
                             "ok": context.get("canvasHash") == baseline.get("canvasHash")})
        if baseline.get("audioHash") is not None:
            for name in ("same", "cross", "blank", "srcdoc"):
                context = contexts.get(name)
                if isinstance(context, dict) and "error" not in context:
                    rows.append({"context": name, "field": "audioHash", "expected": baseline.get("audioHash"),
                                 "observed": context.get("audioHash"),
                                 "ok": context.get("audioHash") == baseline.get("audioHash")})

    failed = [row for row in rows if not row.get("ok")]
    return {"rows": rows, "problems": failed, "passed": not failed}


def run_case(
    persona: Dict[str, Any],
    chrome: Optional[str] = None,
    extension: Optional[str] = None,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    top = ContextServer(top=True).start()
    cross = ContextServer(top=False).start()
    session = None
    try:
        # This probe measures the shipped JavaScript Date/Intl patch, so it
        # leaves CDP's timezone override off.
        session = launch(persona, url=top.url + "/", headless=True, chrome=chrome,
                         extension=extension, emulate_timezone=False)
        if extension and name:
            # The extension's DNR rule is what carries the persona through
            # worker-originated fetches.  Select the same persona in extension
            # storage as the launcher applied through CDP, then reload so the
            # first page and every worker see one identity.
            session.evaluate_extension(
                "(async () => { await chrome.storage.local.set({active: %s, enabled: true});"
                " return await chrome.storage.local.get(null); })()" % json.dumps(name)
            )
            time.sleep(1.5)
            session.goto(top.url + "/")
        time.sleep(0.4)
        if extension and session.extension_id is None:
            raise LaunchError("extension did not load: %s" % (session.extension_error or "unknown"))
        contexts = session.evaluate("(" + RUN_JS + ")(" + json.dumps(cross.url) + ")")
    finally:
        if session is not None:
            session.close()
        cross.stop()
        top.stop()
    if not isinstance(contexts, dict):
        raise LaunchError("cross-context probe returned %r" % (contexts,))
    expected = expected_values(persona)
    audit = audit_contexts(contexts, expected)
    return {"persona": persona, "expected": expected, "contexts": contexts,
            "extension": bool(extension), **audit}


def verify_cross_context(
    browser: str = "chrome",
    platforms: Sequence[str] = ("windows", "mac"),
    chrome: Optional[str] = None,
    extension: Optional[str] = None,
) -> Dict[str, Any]:
    binary = chrome or chrome_path()
    if not binary:
        raise LaunchError("no Chrome/Chromium/Brave/Edge binary found")
    root = Path(__file__).resolve().parents[1]
    extension = extension or str(root / "extension")
    mirror_path = Path(extension) / "personas.json"
    mirror = json.loads(mirror_path.read_text(encoding="utf-8"))
    cases = []
    for platform in platforms:
        prefix = "%s-%s-" % (browser, platform)
        names = sorted(name for name in (mirror.get("personas") or {}) if name.startswith(prefix))
        if not names:
            raise LaunchError("no %s persona in %s" % (prefix, mirror_path))
        name = names[0]
        persona = (mirror.get("personas") or {})[name]
        result = run_case(persona, chrome=binary, extension=extension, name=name)
        result["seed"] = name
        cases.append(result)
    return {
        "browser": browser,
        "extension": extension,
        "cases": cases,
        "passed": all(case["passed"] for case in cases),
    }


def format_report(result: Dict[str, Any], trim: int = 42) -> str:
    lines = ["cross-context coherence report", "browser: %s (extension: %s)" % (
        result.get("browser"), result.get("extension", "none")
    )]
    for case in result.get("cases", []):
        persona = case["persona"]
        lines.append("")
        lines.append("PERSONA %s/%s  seed=%s  timezone=%s" % (
            persona.get("browser"), persona.get("platform"), case.get("seed"), persona.get("timezone")
        ))
        lines.append("%-8s %-25s %-*s %-*s %s" % (
            "CONTEXT", "FIELD", trim, "EXPECTED", trim, "OBSERVED", "RESULT"
        ))
        for row in case["rows"]:
            lines.append("%-8s %-25s %-*s %-*s %s" % (
                row["context"], row["field"], trim, str(row["expected"])[:trim],
                trim, str(row["observed"])[:trim], "ok" if row["ok"] else "FAIL"
            ))
        lines.append("case result: %s (%d checks, %d mismatches)" % (
            "PASS" if case["passed"] else "FAIL",
            len(case["rows"]), len(case["problems"])
        ))
    lines.append("")
    lines.append("RESULT: %s" % ("PASS" if result.get("passed") else "FAIL"))
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - manual entry point
    import sys

    try:
        result = verify_cross_context()
    except LaunchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        raise SystemExit(1)
    print(format_report(result))
    raise SystemExit(0 if result["passed"] else 1)
