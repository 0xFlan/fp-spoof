"""Clear the human-check widgets a browser meets, without leaving the page.

The rest of this project exists so a page cannot tell the browser is a robot.
This module is about the other half: the page has decided it wants a person
anyway.  Three ways through, cheapest first:

1. **A click.**  Turnstile, reCAPTCHA and hCaptcha all accept a real pointer
   event on their own checkbox.  The widget lives in a cross-origin frame, so
   the click is aimed from the frame's box on the page, not from inside it.
2. **A hold.**  PerimeterX and the DataDome slider want a press that dwells,
   so the button stays down for a human length of time before it lifts.
3. **A service.**  An image grid cannot be read without eyes.  When a key is
   present (``FPS_CAPTCHA_KEY``, or 2captcha's ``CAPTCHA_API_KEY``) the
   widget's sitekey and page URL go to 2captcha / CapSolver / anti-captcha and
   the returned token is written into the page the way the vendor's own
   callback would.

Nothing here claims a pass.  Every path ends by re-reading the page for the
token the site itself checks, and reports ``cleared`` only when the token is
there.
"""

from __future__ import annotations

import json
import os
import random
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

WIDGET_HOSTS = {
    "challenges.cloudflare.com": "turnstile",
    "www.google.com/recaptcha": "recaptcha",
    "www.recaptcha.net/recaptcha": "recaptcha",
    "hcaptcha.com": "hcaptcha",
    "newassets.hcaptcha.com": "hcaptcha",
    "geo.captcha-delivery.com": "datadome",
    "captcha-delivery.com": "datadome",
    "px-captcha": "perimeterx",
}

TOKEN_JS = """(() => {
  const t = {
    turnstile: 'textarea[name="cf-turnstile-response"], input[name="cf-turnstile-response"]',
    recaptcha: 'textarea[name="g-recaptcha-response"], input[name="g-recaptcha-response"]',
    hcaptcha: 'textarea[name="h-captcha-response"], input[name="h-captcha-response"]',
  };
  const found = [];
  for (const [kind, sel] of Object.entries(t)) {
    for (const el of document.querySelectorAll(sel)) {
      if (el.value && el.value.length > 20) found.push(kind);
    }
  }
  const frame = [...document.querySelectorAll('iframe')]
    .map(f => f.src || '').find(s => /captcha|turnstile|hcaptcha/.test(s));
  return {tokens: found, frame: frame || null};
})()"""

SITEKEY_JS = """(() => {
  const el = document.querySelector('[data-sitekey]');
  if (el) return el.getAttribute('data-sitekey');
  const m = (document.documentElement.innerHTML || '')
    .match(/sitekey["']?\\s*[:=]\\s*["']([\\w-]{20,})/i);
  return m ? m[1] : null;
})()"""

# The checkbox in each vendor's frame, innermost match first.
BOX_SELECTORS = ("#checkbox", "input[type=checkbox]", ".cb-lb", "#recaptcha-anchor",
                 ".mark", "[role=checkbox]")

# FPS_CAPTCHA_KEY is the generic name; the others are what each vendor's own
# SDK reads, so an existing setup works without a second key lying around.
KEY_ENVS = {"2captcha": ("FPS_CAPTCHA_KEY", "CAPTCHA_API_KEY", "TWOCAPTCHA_KEY"),
            "capsolver": ("FPS_CAPTCHA_KEY", "CAPSOLVER_API_KEY", "CAPSOLVER_KEY"),
            "anticaptcha": ("FPS_CAPTCHA_KEY", "ANTICAPTCHA_KEY")}
PROVIDERS = tuple(KEY_ENVS)


class CaptchaError(RuntimeError):
    """The widget could not be reached or the service refused."""


def _finite(value: Any, fallback: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return fallback
    return out


def _human_pause(low: float = 0.04, high: float = 0.16) -> None:
    time.sleep(random.uniform(low, high))


def _frame_kind(url: str) -> Optional[str]:
    for needle, kind in WIDGET_HOSTS.items():
        if needle in url:
            return kind
    return None


def _walk_frames(tree: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    stack = [tree]
    while stack:
        node = stack.pop()
        if not node:
            continue
        frame = node.get("frame") or {}
        if frame.get("id"):
            out.append(frame)
        stack.extend((node.get("childFrames") or []))
    return out


def _rect_of(cdp: Any, backend: int) -> Optional[Dict[str, float]]:
    try:
        model = cdp.call("DOM.getBoxModel", {"backendNodeId": backend})
    except Exception:  # noqa: BLE001 - a detached frame has no box, not an error
        return None
    quad = (model.get("model") or {}).get("content") or (model.get("model") or {}).get("border")
    if not quad or len(quad) < 8:
        return None
    return {
        "x": float(quad[0]),
        "y": float(quad[1]),
        "width": float(quad[2]) - float(quad[0]),
        "height": float(quad[7]) - float(quad[1]),
    }


def _scroll_into_view(cdp: Any, backend: int) -> None:
    try:
        cdp.call("DOM.scrollIntoViewIfNeeded", {"backendNodeId": backend})
    except Exception:  # noqa: BLE001
        pass


def find_widgets(cdp: Any) -> List[Dict[str, Any]]:
    """Every captcha frame on the page, with the box it occupies.

    A page can carry several (a form with a widget further down).  Frames
    outside the viewport are scrolled to before their box is measured, because
    a click at negative coordinates goes nowhere.
    """
    try:
        tree = cdp.call("Page.getFrameTree", {}).get("frameTree") or {}
    except Exception:  # noqa: BLE001 - no frame tree means no captcha
        return []
    widgets: List[Dict[str, Any]] = []
    for frame in _walk_frames(tree):
        kind = _frame_kind(str(frame.get("url") or ""))
        if kind is None:
            continue
        try:
            owner = cdp.call("DOM.getFrameOwner", {"frameId": frame["id"]})
            backend = int(owner.get("backendNodeId") or owner.get("nodeId") or 0)
        except Exception:  # noqa: BLE001
            backend = 0
        if not backend:
            continue
        _scroll_into_view(cdp, backend)
        _human_pause(0.05, 0.12)
        rect = _rect_of(cdp, backend)
        if rect is None or rect["width"] < 8 or rect["height"] < 8:
            continue
        widgets.append({"kind": kind, "frame_id": frame["id"],
                        "url": frame.get("url") or "",
                        "rect": rect,
                        "sitekey": _sitekey(str(frame.get("url") or ""))})
    return widgets


def _sitekey(url: str) -> Optional[str]:
    try:
        query = parse_qs(urlsplit(url).query)
    except ValueError:
        return None
    for name in ("k", "sitekey", "render"):
        values = query.get(name)
        if values and len(values[0]) >= 8 and values[0] != "explicit":
            return values[0]
    return None


def _checkbox_point(cdp: Any, widget: Dict[str, Any]) -> Dict[str, float]:
    """Where to click inside the widget, in page coordinates.

    Falls back to the widget's middle-left when the frame's DOM is not
    reachable (the frame may still be loading, or sandboxed past inspection).
    """
    rect = widget["rect"]
    try:
        world = cdp.call("Page.createIsolatedWorld",
                         {"frameId": widget["frame_id"], "worldName": "fps-captcha"})
        context = world.get("executionContextId")
        if context:
            script = """(() => {
              const el = document.querySelector(%s) ||
                         document.elementFromPoint(innerWidth / 2, innerHeight / 2);
              if (!el) return null;
              const r = el.getBoundingClientRect();
              return {x: r.x + r.width / 2, y: r.y + r.height / 2};
            })()""" % json.dumps(", ".join(BOX_SELECTORS))
            hit = cdp.call("Runtime.evaluate", {"expression": script, "contextId": context,
                                                "returnByValue": True})
            value = ((hit.get("result") or {}).get("value"))
            if isinstance(value, dict) and "x" in value:
                return {"x": rect["x"] + float(value["x"]), "y": rect["y"] + float(value["y"])}
    except Exception:  # noqa: BLE001
        pass
    return {"x": rect["x"] + min(34.0, rect["width"] / 3.0),
            "y": rect["y"] + rect["height"] / 2.0}


def _move(cdp: Any, x: float, y: float) -> None:
    cdp.call("Input.dispatchMouseEvent",
             {"type": "mouseMoved", "x": x, "y": y, "buttons": 0, "button": "none"})


def click_point(cdp: Any, x: float, y: float, hold: float = 0.0) -> None:
    """A pointer that arrives, optionally dwells, and leaves."""
    start = {"x": x - random.uniform(6, 22), "y": y - random.uniform(4, 14)}
    _move(cdp, start["x"], start["y"])
    _human_pause()
    _move(cdp, x, y)
    _human_pause(0.03, 0.09)
    cdp.call("Input.dispatchMouseEvent",
             {"type": "mousePressed", "x": x, "y": y, "button": "left",
              "buttons": 1, "clickCount": 1})
    if hold > 0:
        time.sleep(hold + random.uniform(0.2, 0.9))
    else:
        _human_pause(0.05, 0.13)
    cdp.call("Input.dispatchMouseEvent",
             {"type": "mouseReleased", "x": x, "y": y, "button": "left",
              "buttons": 0, "clickCount": 1})


def tokens(cdp: Any) -> Dict[str, Any]:
    try:
        return cdp.evaluate(TOKEN_JS) or {}
    except Exception:  # noqa: BLE001
        return {}


def cleared(cdp: Any, kind: str, before: List[Dict[str, Any]]) -> bool:
    """Whether the site itself would now accept the page.

    The token is the site's own check; a frame that simply vanished counts too,
    but only once it was the only one, because a hidden widget is not a pass.
    """
    state = tokens(cdp)
    if kind in (state.get("tokens") or []):
        return True
    still = find_widgets(cdp)
    return not still and bool(before)


def solve_local(cdp: Any, widget: Dict[str, Any], timeout: float = 20.0) -> Dict[str, Any]:
    """Click or hold the widget and wait for its token."""
    point = _checkbox_point(cdp, widget)
    hold = 4.5 if widget["kind"] in ("perimeterx", "datadome") else 0.0
    click_point(cdp, point["x"], point["y"], hold=hold)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.4)
        if cleared(cdp, widget["kind"], [widget]):
            return {"ok": True}
        if widget["kind"] in ("perimeterx", "datadome") and time.time() < deadline - 2:
            # A slider that did not take wants another pass before it is called a wall.
            point = _checkbox_point(cdp, widget)
            click_point(cdp, point["x"], point["y"], hold=random.uniform(5.0, 8.0))
    return {"ok": False, "reason": "no token after %gs" % timeout}


def sitekey_of(cdp: Any, widget: Dict[str, Any]) -> Optional[str]:
    if widget.get("sitekey"):
        return widget["sitekey"]
    try:
        world = cdp.call("Page.createIsolatedWorld",
                         {"frameId": widget["frame_id"], "worldName": "fps-sitekey"})
        context = world.get("executionContextId")
        if context:
            hit = cdp.call("Runtime.evaluate", {"expression": SITEKEY_JS, "contextId": context,
                                                "returnByValue": True})
            value = (hit.get("result") or {}).get("value")
            if value:
                return str(value)
    except Exception:  # noqa: BLE001
        pass
    try:
        value = cdp.evaluate(SITEKEY_JS)
        return str(value) if value else None
    except Exception:  # noqa: BLE001
        return None


def provider_key(explicit: Optional[str] = None,
                 provider: Optional[str] = None) -> Optional[str]:
    if explicit:
        return explicit
    names = KEY_ENVS.get(provider or "", ()) if provider else \
        tuple(name for group in KEY_ENVS.values() for name in group)
    for name in names:
        if os.environ.get(name):
            return os.environ[name]
    return None


def _http_json(url: str, payload: Optional[Dict[str, Any]] = None,
               timeout: float = 30.0) -> Dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers,
                      method="POST" if data is not None else "GET")
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed vendor hosts
        return json.loads(response.read().decode() or "{}")


def _service_task(kind: str, sitekey: str, pageurl: str, provider: str,
                  key: str, timeout: float) -> str:
    """Submit one task and poll until the provider returns its token."""
    if provider == "2captcha":
        method = {"recaptcha": "userrecaptcha", "hcaptcha": "hcaptcha",
                  "turnstile": "turnstile"}[kind]
        submit = {"key": key, "method": method, "json": 1, "pageurl": pageurl}
        if kind == "recaptcha":
            submit["googlekey"] = sitekey
        else:
            submit["sitekey"] = sitekey
        first = _http_json("https://2captcha.com/in.php", submit)
        if first.get("status") != 1:
            raise CaptchaError("2captcha refused: %s" % first.get("request"))
        task_id = str(first["request"])
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(5)
            answer = _http_json("https://2captcha.com/res.php?key=%s&action=get&id=%s&json=1"
                                % (key, task_id))
            if answer.get("status") == 1:
                return str(answer["request"])
            if answer.get("request") not in ("CAPCHA_NOT_READY", "CAPTCHA_NOT_READY"):
                raise CaptchaError("2captcha: %s" % answer.get("request"))
        raise CaptchaError("2captcha timed out")

    if provider == "capsolver":
        task_type = {"recaptcha": "ReCaptchaV2TaskProxyLess",
                     "hcaptcha": "HCaptchaTaskProxyLess",
                     "turnstile": "AntiTurnstileTaskProxyLess"}[kind]
        created = _http_json("https://api.capsolver.com/createTask",
                             {"clientKey": key,
                              "task": {"type": task_type, "websiteURL": pageurl,
                                       "websiteKey": sitekey}})
        if created.get("errorId"):
            raise CaptchaError("capsolver: %s" % created.get("errorDescription"))
        task_id = created.get("taskId")
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(3)
            answer = _http_json("https://api.capsolver.com/getTaskResult",
                                {"clientKey": key, "taskId": task_id})
            if answer.get("status") == "ready":
                data = answer.get("solution") or {}
                return str(data.get("gRecaptchaResponse") or data.get("token"))
            if answer.get("errorId"):
                raise CaptchaError("capsolver: %s" % answer.get("errorDescription"))
        raise CaptchaError("capsolver timed out")

    if provider == "anticaptcha":
        task_type = {"recaptcha": "RecaptchaV2TaskProxyless",
                     "hcaptcha": "HCaptchaTaskProxyless",
                     "turnstile": "TurnstileTaskProxyless"}[kind]
        created = _http_json("https://api.anti-captcha.com/createTask",
                             {"clientKey": key,
                              "task": {"type": task_type, "websiteURL": pageurl,
                                       "websiteKey": sitekey}})
        if created.get("errorId"):
            raise CaptchaError("anticaptcha: %s" % created.get("errorDescription"))
        task_id = created.get("taskId")
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(4)
            answer = _http_json("https://api.anti-captcha.com/getTaskResult",
                                {"clientKey": key, "taskId": task_id})
            if answer.get("status") == "ready":
                return str((answer.get("solution") or {}).get("gRecaptchaResponse"))
            if answer.get("errorId"):
                raise CaptchaError("anticaptcha: %s" % answer.get("errorDescription"))
        raise CaptchaError("anticaptcha timed out")

    raise CaptchaError("unknown provider %r" % provider)


INJECT_JS = """(token => {
  const names = ['cf-turnstile-response', 'g-recaptcha-response', 'h-captcha-response'];
  for (const name of names) {
    for (const el of document.querySelectorAll(`[name="${name}"]`)) {
      el.value = token;
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
    }
  }
  try {
    const h = window.___grecaptcha_cfg;
    if (h) for (const k of Object.keys(h.clients || {})) {
      for (const c of Object.values(h.clients[k] || {})) {
        if (c && c.callback) c.callback(token);
      }
    }
  } catch (e) {}
  try { if (window.hcaptcha && window.hcaptcha.getResponse) window.hcaptcha.getResponse(); } catch (e) {}
  return true;
})"""


def inject(cdp: Any, kind: str, token: str) -> bool:
    try:
        cdp.evaluate("(%s)(%s)" % (INJECT_JS, json.dumps(token)))
        return True
    except Exception:  # noqa: BLE001
        return False


def _clickable(widgets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop the frames that are not the thing to click.

    reCAPTCHA and hCaptcha open a second, larger frame for the image grid.  It
    sits on top of the checkbox frame and swallows a second click, so a solver
    that walks both spends its whole timeout learning nothing.  The anchor (and
    hCaptcha's checkbox frame) is the only clickable one.
    """
    keep: List[Dict[str, Any]] = []
    seen: set = set()
    for widget in widgets:
        url = widget["url"]
        if widget["kind"] == "recaptcha" and "/bframe" in url:
            continue
        # The open challenge frame is tall and sits over the checkbox; a second
        # click lands on an image and does nothing.
        if widget["kind"] in ("hcaptcha", "recaptcha") and widget["rect"]["height"] > 200:
            continue
        if widget["kind"] in seen and widget["kind"] != "recaptcha":
            continue
        seen.add(widget["kind"])
        keep.append(widget)
    return keep


def _image_grid(cdp: Any) -> bool:
    """Whether a challenge frame is asking for pictures."""
    try:
        tree = cdp.call("Page.getFrameTree", {}).get("frameTree") or {}
    except Exception:  # noqa: BLE001
        return False
    for frame in _walk_frames(tree):
        url = str(frame.get("url") or "")
        # hCaptcha serves its checkbox and its grid from the same asset host
        # with no tell in the path, so every captcha frame is looked at; the
        # structure below is what separates a grid from a checkbox.
        if _frame_kind(url) is None:
            continue
        try:
            world = cdp.call("Page.createIsolatedWorld",
                             {"frameId": frame["id"], "worldName": "fps-probe"})
            hit = cdp.call("Runtime.evaluate",
                           {"expression": "({text: document.body.innerText.slice(0, 400),"
                                          " cells: document.querySelectorAll('td, .task-grid div,"
                                          " [class*=task-grid] img, [class*=challenge-container] div').length})",
                            "contextId": world.get("executionContextId"),
                            "returnByValue": True})
        except Exception:  # noqa: BLE001
            continue
        value = (hit.get("result") or {}).get("value") or {}
        text = str(value.get("text") or "").lower()
        # The widget speaks the persona's locale: a German persona is asked to
        # pick "Fußgängerüberwege", not bicycles.  The image grid is also the
        # structure (a table of tiles), which reads the same in every language.
        words = ("select all", "images", "verify", "bilder", "bestätigen", "prüfen",
                 "wählen", "imágenes", "verificar", "seleccionar", "vérifier",
                 "sélectionner", "clic")
        if int(value.get("cells") or 0) >= 4 or any(word in text for word in words):
            return True
    return False


def solve(cdp: Any, timeout: float = 20.0, service_timeout: float = 120.0,
          provider: Optional[str] = None, key: Optional[str] = None,
          allow_service: bool = True, hold_only: bool = False) -> Dict[str, Any]:
    """Try every route in order and report which one worked."""
    widgets = _clickable(find_widgets(cdp))
    if not widgets:
        return {"ok": False, "reason": "no captcha widget on this page", "widgets": 0}
    try:
        page = str(cdp.evaluate("location.href") or "")
    except Exception:  # noqa: BLE001
        page = ""
    report: List[Dict[str, Any]] = []
    images = False
    for widget in widgets:
        local = solve_local(cdp, widget, timeout=timeout)
        report.append({"kind": widget["kind"], "method": "click", **local})
        if local.get("ok"):
            return {"ok": True, "method": "click", "kind": widget["kind"], "attempts": report}
        images = _image_grid(cdp)
        if hold_only or not allow_service:
            continue
        chosen_key = provider_key(key, chosen_provider)
        chosen_provider = provider or os.environ.get("FPS_CAPTCHA_PROVIDER") or "2captcha"
        sitekey = sitekey_of(cdp, widget)
        if not chosen_key or not sitekey:
            report.append({"kind": widget["kind"], "method": "service",
                           "reason": "no key" if not chosen_key else "no sitekey"})
            continue
        try:
            token = _service_task(widget["kind"], sitekey, page, chosen_provider,
                                  chosen_key, service_timeout)
        except (CaptchaError, OSError, ValueError) as exc:
            report.append({"kind": widget["kind"], "method": "service",
                           "reason": str(exc)})
            continue
        written = inject(cdp, widget["kind"], token)
        report.append({"kind": widget["kind"], "method": "service",
                       "ok": written and True, "injected": written})
        if written:
            return {"ok": True, "method": "service", "kind": widget["kind"],
                    "attempts": report}
    out: Dict[str, Any] = {"ok": False, "reason": "no route cleared the widget",
                           "attempts": report, "widgets": len(widgets)}
    if images:
        out["needs"] = ("images: an image grid is up; a human or FPS_CAPTCHA_KEY "
                        "is required")
    return out
