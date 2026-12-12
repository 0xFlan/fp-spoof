"""Launch a Chromium-family browser with a persona applied.

Two layers are covered:

* **Network** — ``Emulation.setUserAgentOverride`` with ``userAgentMetadata``
  rewrites the ``User-Agent`` and ``sec-ch-ua*`` headers, plus locale/timezone
  and metrics overrides.  An extension alone cannot do this consistently.
* **JavaScript** — the same ``extension/src/patch.js`` used by the add-on is
  injected with ``Page.addScriptToEvaluateOnNewDocument``, so it runs before
  any page script and the extension and launcher can never drift apart.
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from fix.redact import redact_persona
from fpr import assets, net
from fpr.socks import Socks5Relay, SocksRelayError
from fpr.tlsbridge import TlsBridge, TlsBridgeError
from launcher.cdp import CDPError, PipeCDP
from launcher.worker_targets import SOURCES_JS, WorkerTargets

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]

CH_PLATFORM = {
    "windows": "Windows",
    "mac": "macOS",
    "linux": "Linux",
    "ios": "iOS",
}


class LaunchError(RuntimeError):
    """Raised when a browser cannot be started or driven."""


def chrome_path() -> Optional[str]:
    """Best installed Chromium-family binary, or ``None``."""
    override = os.environ.get("FPSPOOF_CHROME")
    if override:
        return override if Path(override).exists() else None
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    for name in ("google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def patch_source(persona: Dict[str, Any]) -> str:
    """Persona prelude + the shared patch script, ready to inject."""
    try:
        patch = assets.patch_file()
    except assets.AssetError as exc:
        raise LaunchError(str(exc)) from exc
    # ``patch.js`` runs in the page's MAIN world. The network credentials are
    # applied by the extension worker / browser flags, never exposed to a page.
    payload = json.dumps(redact_persona(persona), default=str, sort_keys=True)
    return "window.__FPS_PERSONA__ = %s;\n%s" % (payload, patch.read_text(encoding="utf-8"))


# Chromium's client-hint request headers, mirroring ``extension/src/hints.js``.
# The identity trio plus the set a site asks for with ``Accept-CH``: Chrome sends
# the prefers-* ones by default and the rest once a page opts in, which is how a
# fingerprint test reads them. A Safari persona arriving with Sec-CH-DPR and
# Sec-CH-Prefers-Color-Scheme is Chromium answering under a Safari user agent.
HINT_HEADERS = (
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "sec-ch-ua-platform-version",
    "sec-ch-ua-arch",
    "sec-ch-ua-bitness",
    "sec-ch-ua-model",
    "sec-ch-ua-full-version",
    "sec-ch-ua-full-version-list",
    "sec-ch-ua-wow64",
    "sec-ch-ua-form-factors",
    "sec-ch-prefers-color-scheme",
    "sec-ch-prefers-reduced-motion",
    "sec-ch-prefers-reduced-transparency",
    "sec-ch-prefers-contrast",
    "sec-ch-forced-colors",
    "sec-ch-viewport-width",
    "sec-ch-viewport-height",
    "sec-ch-width",
    "sec-ch-dpr",
    "sec-ch-device-memory",
    "sec-ch-lang",
    "sec-ch-save-data",
    "viewport-width",
    "viewport-height",
    "dpr",
    "device-memory",
    "rtt",
    "downlink",
    "ect",
    "save-data",
)

# The tokens a page opts in to with ``Accept-CH``. The identity trio is sent
# without asking and is not one of them.
ACCEPT_CH_HINTS = (
    "viewport-width",
    "viewport-height",
    "width",
    "dpr",
    "device-memory",
    "rtt",
    "downlink",
    "ect",
    "save-data",
    "sec-ch-prefers-color-scheme",
    "sec-ch-prefers-reduced-motion",
    "sec-ch-prefers-reduced-transparency",
    "sec-ch-prefers-contrast",
    "sec-ch-forced-colors",
)

HINT_BROWSERS = ("chrome", "edge")


def _is_hint_header(name: str) -> bool:
    """Whether ``name`` is a request header only a Chromium browser sends."""
    return name.startswith("sec-ch-") or name in HINT_HEADERS


def sends_client_hints(persona: Optional[Dict[str, Any]]) -> bool:
    """Whether the persona's engine sends ``sec-ch-ua*`` client hints.

    Client hints are a Chromium feature. Safari and Firefox send none and expose
    no ``navigator.userAgentData``, so a persona claiming either engine must not
    carry Chromium's hints -- the extension keeps the same rule in
    ``extension/src/hints.js``.
    """
    return str((persona or {}).get("browser") or "") in HINT_BROWSERS


def user_agent_metadata(persona: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Chrome's user-agent metadata for ``persona``, or ``None`` for no hints.

    Chrome derives every ``sec-ch-ua*`` request header and the
    ``navigator.userAgentData`` values from this object. The protocol rejects
    ``null`` for it, so the way to send no hints is to leave the parameter out:
    an empty object still produced ``sec-ch-ua: ""`` beside a real
    ``sec-ch-ua-platform: "macOS"``, which is Chromium telling a server it is
    Chromium under a Safari user agent.
    """
    if not sends_client_hints(persona):
        return None
    uad = persona.get("userAgentData") or {}
    version = str(persona.get("version") or "")
    brands = [{"brand": b.get("brand", ""), "version": str(b.get("version", ""))} for b in uad.get("brands") or []]
    return {
        "brands": brands,
        "fullVersionList": [{"brand": b["brand"], "version": version} for b in brands] or [],
        "fullVersion": version,
        "platform": CH_PLATFORM.get(str(persona.get("platform")), "Windows"),
        "platformVersion": str(uad.get("platformVersion") or "10.0.0"),
        "architecture": str(uad.get("architecture") or "x86"),
        "model": "",
        "mobile": bool(uad.get("mobile")),
        "bitness": str(uad.get("bitness") or "64"),
        "wow64": False,
    }


def apply_persona_overrides(send, persona: Dict[str, Any], source: str,
                            emulate_timezone: bool = True) -> None:
    """Send the persona's emulation calls, in the order a page must see them.

    ``send(method, params)`` is transport-agnostic: the launcher passes its pipe
    client, a browsing session passes its socket, so both apply the same values
    from the same place instead of two copies of the same list.
    """
    override: Dict[str, Any] = {
        "userAgent": persona.get("ua") or "",
        "acceptLanguage": ",".join(persona.get("languagesZ") or ["en-US"]),
        "platform": persona.get("platformKey") or "Win32",
    }
    metadata = user_agent_metadata(persona)
    if metadata is not None:
        override["userAgentMetadata"] = metadata
    send("Emulation.setUserAgentOverride", override)
    send(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": int(persona.get("screenX") or 1920),
            "height": int(persona.get("screenY") or 1080),
            "deviceScaleFactor": float(persona.get("pixelRatio") or 1.0),
            "mobile": bool((persona.get("userAgentData") or {}).get("mobile")),
            "screenWidth": int(persona.get("screenX") or 1920),
            "screenHeight": int(persona.get("screenY") or 1080),
        },
    )
    if persona.get("timezone") and emulate_timezone:
        send("Emulation.setTimezoneOverride", {"timezoneId": persona["timezone"]})
    if persona.get("languagesZ"):
        send("Emulation.setLocaleOverride", {"locale": persona["languagesZ"][0]})
    # `Page.addScriptToEvaluateOnNewDocument` answers with an identifier whether
    # or not the Page domain is enabled, but installs nothing until it is.  A
    # browsing session sent it on a fresh socket, read `typeof
    # window.__FPS_PERSONA__` as `undefined`, and reported the stock screen, the
    # stock plugin array and `availHeight` from the metrics override: the whole
    # JavaScript layer of the persona was missing while every command reported
    # success.  Enabling first costs one call and makes the script real.
    send("Page.enable", {})
    send("Page.addScriptToEvaluateOnNewDocument", {"source": source})


class Session:
    """A running browser with a persona attached."""

    def __init__(
        self,
        process: subprocess.Popen,
        cdp: PipeCDP,
        profile_dir: str,
        session_id: str,
        extension_id: Optional[str] = None,
        extension_error: Optional[str] = None,
        relay: Optional[Socks5Relay] = None,
        bridge: Optional[TlsBridge] = None,
        keep_profile: bool = False,
    ) -> None:
        self.process = process
        self.cdp = cdp
        self.profile_dir = profile_dir
        self.session_id = session_id
        self.extension_id = extension_id
        self.extension_error = extension_error
        self.relay = relay
        self.bridge = bridge
        self.keep_profile = keep_profile
        # Result of running the extension's own network module against the real
        # chrome APIs, when one was applied. None means it was not reachable.
        self.extension_network: Optional[Dict[str, Any]] = None

    def extension_target(self, timeout: float = 20.0) -> Optional[str]:
        """Target id of *this* extension's service worker, once it exists.

        Chrome always runs several component extensions whose workers are also
        ``chrome-extension://`` URLs (they expose metricsPrivate, ttsEngine and
        so on). Matching on the scheme alone silently attached to one of those
        and made ``chrome.proxy`` look absent, so the launched extension id is
        required, with the background script path as a fallback.
        """
        marker = ("chrome-extension://%s/" % self.extension_id
                  if self.extension_id else "/src/background.js")
        deadline = time.time() + timeout
        while time.time() < deadline:
            targets = self.cdp.call("Target.getTargets")["targetInfos"]
            worker = next(
                (t for t in targets
                 if t.get("type") == "service_worker"
                 and marker in (t.get("url") or "")),
                None,
            )
            if worker:
                return worker["targetId"]
            time.sleep(0.2)
        return None

    def evaluate_extension(self, expression: str, timeout: float = 20.0) -> Any:
        """Evaluate in the extension service worker, where ``chrome.*`` lives.

        A page's MAIN world cannot call ``chrome.proxy`` at all, so the only way
        to observe what the extension actually applied is to talk to its worker.
        """
        target = self.extension_target(timeout)
        if target is None:
            raise LaunchError("the extension service worker never started")
        attached = self.cdp.call("Target.attachToTarget", {"targetId": target, "flatten": True})
        session_id = attached["sessionId"]
        try:
            self.cdp.call("Runtime.enable", session_id=session_id)
            return self.cdp.evaluate(expression, session_id=session_id,
                                     await_promise=True)
        finally:
            try:
                self.cdp.call("Target.detachFromTarget", {"sessionId": session_id}, timeout=3)
            except CDPError:
                pass

    def apply_extension_network(self, persona: Dict[str, Any], timeout: float = 20.0) -> Dict[str, Any]:
        """Apply the persona's proxy through the extension's own module.

        The module is imported from the mounted extension, so this executes the
        same ``network.js`` the service worker runs — against the real
        ``chrome.proxy`` and ``chrome.privacy`` APIs — and then reads the applied
        values back instead of trusting the write.
        """
        proxy = net.parse(persona.get("proxy"))
        payload = json.dumps({"name": persona.get("name"), "proxy": proxy})
        expression = (
            "(async () => {"
            "  if (typeof self.__FPS_APPLY_NETWORK__ !== 'function') {"
            "    return { error: 'network hook missing in the worker' };"
            "  }"
            "  const state = await chrome.storage.local.get(null);"
            "  const name = %s.name || state.active;"
            "  if (name) {"
            "    const overrides = { ...(state.overrides || {}) };"
            "    overrides[name] = { ...(overrides[name] || {}), proxy: %s.proxy };"
            "    await chrome.storage.local.set({ overrides });"
            "  }"
            "  return await self.__FPS_APPLY_NETWORK__(chrome, %s);"
            "})()" % (payload, payload, payload)
        )
        applied = self.evaluate_extension(expression, timeout=timeout)
        observed = self.evaluate_extension(
            "(async () => ({"
            "  proxy: (await chrome.proxy.settings.get({})).value,"
            "  webrtc: (await chrome.privacy.network.webRTCIPHandlingPolicy.get({})).value"
            "}))()",
            timeout=timeout,
        )
        result = {"applied": applied, "observed": observed}
        self.extension_network = result
        return result

    def goto(self, url: str, timeout: float = 30.0) -> None:
        self.cdp.call("Page.navigate", {"url": url}, session_id=self.session_id, timeout=timeout)
        self._wait_loaded(timeout)

    def reload(self, timeout: float = 30.0) -> None:
        self.cdp.call("Page.reload", {}, session_id=self.session_id, timeout=timeout)
        self._wait_loaded(timeout)

    def _wait_loaded(self, timeout: float) -> None:
        """Wait for load while handing every worker target its persona.

        A worker paused at its first line stays paused until someone resumes
        it, so this cannot be a plain ``wait_for``: the attachedToTarget event
        has to be acted on rather than queued.  A page that never fires load is
        still inspectable, which is why the timeout is not an error.
        """
        pump = getattr(self, "pump_workers", None)
        workers = getattr(self, "workers", None)
        if workers is not None:
            workers.forget()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if pump is not None:
                try:
                    pump(budget=0.05)
                except CDPError:
                    pass
            if workers is not None and workers.saw("Page.loadEventFired"):
                return
            try:
                event = self.cdp.poll(timeout=0.1)
            except CDPError:
                return
            if event is not None and event.get("method") == "Page.loadEventFired":
                return

    def evaluate(self, expression: str) -> Any:
        pump = getattr(self, "pump_workers", None)
        if pump is not None:
            try:
                pump(budget=0.1)
            except CDPError:
                pass
        return self.cdp.evaluate(expression, session_id=self.session_id, await_promise=True)

    def wait(self) -> int:
        return self.process.wait()

    def close(self) -> None:
        try:
            self.cdp.call("Browser.close", timeout=5)
        except (CDPError, OSError):
            pass
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        self.cdp.close()
        if not self.keep_profile:
            shutil.rmtree(self.profile_dir, ignore_errors=True)
        if self.bridge is not None:
            self.bridge.close()
        if self.relay is not None:
            self.relay.close()


def proxy_args(
    proxy: Optional[Dict[str, Any]],
    persona: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Chrome flags for a persona proxy.

    Pure on purpose: the flag list can be asserted without starting a browser,
    and the command line is the only place the launcher can affect the egress
    address at all.  The WebRTC guard is a persona choice, so ``off`` must also
    remove the browser-level non-proxied-UDP block.
    """
    try:
        payload = net.parse(proxy)
    except net.ProxyError:
        return []
    if not payload:
        return []
    if payload.get("mode") == "system":
        return []
    if payload.get("mode") == "direct":
        return ["--no-proxy-server"]
    if not payload.get("host") or not payload.get("port"):
        return []
    flags = [
        "--proxy-server=%s://%s:%s" % (payload["scheme"], payload["host"], payload["port"]),
    ]
    guard = not persona or str(persona.get("webrtcPolicy") or "filter").lower() != "off"
    if guard:
        flags.append(WEBRTC_UDP_FLAG)
        # Everything is proxied, so every name can be resolved by the proxy.
        # Without this Chrome still resolves locally for its own prefetch and
        # connection paths, which is a DNS leak even when the TCP path is
        # proxied; ``dns: system`` opts back out for a route that needs it.
        if payload.get("dns") != "system" and payload.get("scheme") != "socks4":
            # The proxy's own name (and the STUN name ICE needs for srflx)
            # cannot be resolved *through* the proxy; everything else can.
            bypass = [item for item in (payload.get("bypass") or []) if item]
            bypass.append(str(payload["host"]))
            bypass.append("stun.l.google.com")
            exclude = "".join(", EXCLUDE %s" % item for item in dict.fromkeys(bypass))
            flags.append("--host-resolver-rules=MAP * ~NOTFOUND%s" % exclude)
            flags.append("--dns-prefetch-disable")
    return flags


WEBRTC_UDP_FLAG = "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"


def webrtc_args(persona: Optional[Dict[str, Any]]) -> List[str]:
    """Chrome flags that ask for the non-proxied-UDP policy.

    ``proxy_args`` adds the same flag only when a proxy carries the traffic.
    Measured on this build: with the flag on the command line and without it,
    an ICE gather returns the same candidates -- Chrome 156 reads the policy
    from an enterprise source, not from the switch alone.  The flag stays
    because a managed profile does honour it, and the page-side guard in
    ``patch.js`` is what removes the addresses either way.

    A persona whose ``webrtcPolicy`` is ``off`` says so deliberately and keeps
    the browser default.
    """
    if str((persona or {}).get("webrtcPolicy") or "filter").lower() == "off":
        return []
    return [WEBRTC_UDP_FLAG]


def launch(
    persona: Dict[str, Any],
    url: str = "about:blank",
    headless: bool = True,
    extension: Optional[str] = None,
    chrome: Optional[str] = None,
    extra_args: Sequence[str] = (),
    proxy: Optional[Dict[str, Any]] = None,
    tls: bool = False,
    tls_fingerprint: Optional[str] = None,
    profile_dir: Optional[str] = None,
    keep_profile: bool = False,
    apply_persona: bool = True,
    emulate_timezone: bool = True,
) -> Session:
    """Start a browser and apply ``persona`` to it.

    ``tls`` starts the optional local uTLS bridge.  A SOCKS5 proxy with
    credentials is automatically wrapped in a loopback no-auth relay, because
    Chrome cannot send SOCKS credentials itself.
    """
    binary = chrome or chrome_path()
    if not binary:
        raise LaunchError("no Chrome/Chromium/Brave/Edge binary found; pass --chrome PATH")
    if not Path(binary).exists():
        raise LaunchError("browser binary not found: %s" % binary)

    source = patch_source(persona) if apply_persona else None
    if profile_dir is None:
        profile_dir = tempfile.mkdtemp(prefix="fpspoof-profile-")
    else:
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
    effective_persona = persona
    local_proxy = proxy
    relay: Optional[Socks5Relay] = None
    bridge: Optional[TlsBridge] = None
    try:
        if tls:
            bridge = TlsBridge.start(persona, fingerprint=tls_fingerprint, upstream=proxy)
            local_proxy = {
                "mode": "fixed_servers",
                "scheme": "http",
                "host": "127.0.0.1",
                "port": bridge.port,
                "bypass": [],
            }
            effective_persona = dict(persona)
            effective_persona["proxy"] = local_proxy
        elif (proxy
              and str(proxy.get("scheme") or "").lower() == "socks5"
              and proxy.get("username") is not None):
            relay = Socks5Relay.from_proxy(proxy).start()
            local_proxy = relay.local_proxy()
            effective_persona = dict(persona)
            effective_persona["proxy"] = local_proxy
    except (TlsBridgeError, SocksRelayError, OSError) as exc:
        if not keep_profile:
            shutil.rmtree(profile_dir, ignore_errors=True)
        if bridge is not None:
            bridge.close()
        if relay is not None:
            relay.close()
        raise LaunchError(str(exc)) from exc

    # fd 3: browser reads commands, fd 4: browser writes replies.
    cmd_read, cmd_write = os.pipe()
    out_read, out_write = os.pipe()

    def _child_setup() -> None:  # pragma: no cover - runs in the child
        os.dup2(cmd_read, 3)
        os.dup2(out_write, 4)

    args: List[str] = [
        binary,
        "--remote-debugging-pipe",
        "--user-data-dir=%s" % profile_dir,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-client-side-phishing-detection",
        "--enable-unsafe-swiftshader",
        "--metrics-recording-only",
        "--password-store=basic",
        "--use-mock-keychain",
        "--lang=%s" % ((persona.get("languagesZ") or ["en-US"])[0]),
    ]
    args.extend(proxy_args(local_proxy, effective_persona))
    for flag in webrtc_args(effective_persona):
        if flag not in args:
            args.append(flag)
    if bridge is not None:
        args.extend(bridge.chrome_args(effective_persona.get("webrtcPolicy")))
    if headless:
        args.append("--headless=new")
    args.extend(extra_args)
    args.append("about:blank")

    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            preexec_fn=_child_setup,
            # 3 and 4 must survive CPython's fd sweep, which runs *after*
            # preexec_fn; without them Chrome reports "pipe descriptors are not open".
            pass_fds=(cmd_read, out_write, 3, 4),
        )
    except Exception as exc:
        os.close(cmd_read)
        os.close(out_write)
        os.close(cmd_write)
        os.close(out_read)
        if not keep_profile:
            shutil.rmtree(profile_dir, ignore_errors=True)
        if bridge is not None:
            bridge.close()
        if relay is not None:
            relay.close()
        raise LaunchError("could not start browser %s: %s" % (binary, exc)) from exc
    os.close(cmd_read)
    os.close(out_write)

    cdp = PipeCDP(process, out_read, cmd_write)
    try:
        cdp.call("Browser.getVersion", timeout=25)
    except CDPError as exc:
        process.kill()
        cdp.close()
        if not keep_profile:
            shutil.rmtree(profile_dir, ignore_errors=True)
        if bridge is not None:
            bridge.close()
        if relay is not None:
            relay.close()
        raise LaunchError("browser did not answer on the debugging pipe: %s" % exc) from exc

    # Branded Chrome 137+ silently ignores --load-extension, so mount the
    # unpacked extension over CDP instead. This is the supported path and it
    # also reports the generated extension id.
    extension_id = None
    extension_error = None
    if extension:
        last_error: Optional[BaseException] = None
        # The first call races the extension service starting up, so retry.
        for attempt in range(5):
            try:
                loaded = cdp.call("Extensions.loadUnpacked", {"path": str(extension)}, timeout=20)
                extension_id = loaded.get("id")
                break
            except CDPError as exc:
                last_error = exc
                time.sleep(0.25 * (attempt + 1))
        if extension_id is None:
            extension_error = str(last_error)

    try:
        targets = cdp.call("Target.getTargets")["targetInfos"]
        page = next((t for t in targets if t.get("type") == "page"), None)
        if page is None:
            created = cdp.call("Target.createTarget", {"url": "about:blank"})
            target_id = created["targetId"]
        else:
            target_id = page["targetId"]

        attached = cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        session_id = attached["sessionId"]

        cdp.call("Page.enable", session_id=session_id)
        cdp.call("Runtime.enable", session_id=session_id)

        workers: Optional[WorkerTargets] = None
        if apply_persona:
            apply_persona_overrides(
                lambda method, params: cdp.call(method, params, session_id=session_id),
                persona, source, emulate_timezone=emulate_timezone,
            )
            # A service worker runs in its own target, out of reach of both the
            # new-document script and the page's emulation.
            workers = WorkerTargets(
                cdp, persona,
                lambda: cdp.evaluate(SOURCES_JS, session_id=session_id),
                session_id=session_id,
            )
            workers.install()
    except CDPError as exc:
        try:
            cdp.call("Browser.close", timeout=3)
        except CDPError:
            process.kill()
        cdp.close()
        if not keep_profile:
            shutil.rmtree(profile_dir, ignore_errors=True)
        if bridge is not None:
            bridge.close()
        if relay is not None:
            relay.close()
        raise LaunchError("could not configure the browser: %s" % exc) from exc

    session = Session(process, cdp, profile_dir, session_id, extension_id, extension_error,
                      relay=relay, bridge=bridge, keep_profile=keep_profile)
    if workers is not None:
        session.workers = workers
        session.pump_workers = workers.pump

    # When the extension is mounted, its own module is what decides the route:
    # a proxy stored on a *different* persona must not fight the one just
    # launched, so the launched persona is written back through the extension
    # before the first navigation. The worker may not exist until a navigation
    # happens, in which case the --proxy-server flag covers the first request
    # and the caller can apply it again once the worker is alive.
    if extension_id:
        try:
            session.apply_extension_network(effective_persona, timeout=3.0)
        except (LaunchError, CDPError):
            session.extension_network = None

    if url and url != "about:blank":
        try:
            session.goto(url)
        except CDPError as exc:
            session.close()
            raise LaunchError("could not navigate to %s: %s" % (url, exc)) from exc
    return session


# --------------------------------------------------------------------------
# rendered fetch
# --------------------------------------------------------------------------

RENDER_JS = r"""
(() => {
  const nav = (performance.getEntriesByType('navigation') || [])[0] || {};
  const root = document.documentElement;
  return {
    url: location.href,
    title: document.title || '',
    status: typeof nav.responseStatus === 'number' ? nav.responseStatus : null,
    readyState: document.readyState,
    html: root ? root.outerHTML : ''
  };
})()
"""


def render(
    persona: Dict[str, Any],
    url: str,
    headless: bool = True,
    extension: Optional[str] = None,
    chrome: Optional[str] = None,
    proxy: Optional[Dict[str, Any]] = None,
    tls: bool = False,
    tls_fingerprint: Optional[str] = None,
    wait: float = 0.0,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """Load ``url`` in a real browser with ``persona`` applied, and return the DOM.

    A site that renders with JavaScript serves an HTTP client an empty shell.
    This is the path that gets the content a person would see, because the page
    runs in a browser whose headers, JavaScript values and route all belong to
    one identity: the persona is applied before the first navigation, not after
    the page has already asked who it is talking to.
    """
    session = launch(persona, url="about:blank", headless=headless, chrome=chrome,
                     extension=extension,
                     proxy=proxy if proxy is not None else persona.get("proxy"),
                     tls=tls, tls_fingerprint=tls_fingerprint)
    try:
        session.goto(url, timeout=timeout)
        if wait and wait > 0:
            time.sleep(float(wait))
        data = session.evaluate(RENDER_JS)
    finally:
        session.close()
    if not isinstance(data, dict):
        raise LaunchError("the page returned no render data")
    return data


# --------------------------------------------------------------------------
# verification
# --------------------------------------------------------------------------

PROBE_JS = r"""
(async () => {
  function hashString(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  const canvas = document.createElement('canvas');
  canvas.width = 220; canvas.height = 60;
  const ctx = canvas.getContext('2d');
  ctx.textBaseline = 'top';
  ctx.font = '14px Arial';
  ctx.fillStyle = '#f60';
  ctx.fillRect(0, 0, 100, 20);
  ctx.fillStyle = '#069';
  ctx.fillText('fp-spoof probe', 4, 22);

  const glCanvas = document.createElement('canvas');
  const gl = glCanvas.getContext('webgl');
  const uad = navigator.userAgentData;
  let nativeOk = false;
  try {
    const desc = Object.getOwnPropertyDescriptor(Navigator.prototype, 'userAgent');
    nativeOk = !!desc && !!desc.get && /\[native code\]/.test(Function.prototype.toString.call(desc.get));
  } catch (e) { nativeOk = false; }

  let highEntropy = null;
  try {
    if (uad && typeof uad.getHighEntropyValues === 'function') {
      const values = await uad.getHighEntropyValues(['architecture', 'bitness', 'platformVersion', 'uaFullVersion']);
      highEntropy = [values.architecture, values.bitness, values.platformVersion, values.uaFullVersion].join('|');
    }
  } catch (e) { highEntropy = null; }

  let audioHash = null;
  try {
    const ctx = new OfflineAudioContext(1, 128, 44100);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    const bytes = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(bytes);
    audioHash = hashString(Array.prototype.join.call(bytes, ','));
  } catch (e) { audioHash = null; }

  let geo = null;
  try {
    if (navigator.geolocation) {
      geo = await new Promise((resolve) => {
        const timer = setTimeout(() => resolve(null), 1500);
        navigator.geolocation.getCurrentPosition(
          (position) => { clearTimeout(timer); resolve([position.coords.latitude, position.coords.longitude]); },
          () => { clearTimeout(timer); resolve(null); },
          { timeout: 1200 }
        );
      });
    }
  } catch (e) { geo = null; }

  return {
    ua: navigator.userAgent,
    platform: navigator.platform,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemory: navigator.deviceMemory === undefined ? null : navigator.deviceMemory,
    languages: (navigator.languages || []).join(','),
    maxTouchPoints: navigator.maxTouchPoints,
    webdriver: navigator.webdriver,
    screenW: screen.width,
    screenH: screen.height,
    availW: screen.availWidth,
    availH: screen.availHeight,
    dpr: window.devicePixelRatio,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    tzOffset: new Date('2024-01-15T12:00:00Z').getTimezoneOffset(),
    resolvedLocale: Intl.DateTimeFormat().resolvedOptions().locale,
    audioHash: audioHash,
    glVendor: gl ? gl.getParameter(37445) : null,
    glRenderer: gl ? gl.getParameter(37446) : null,
    uadBrands: uad ? uad.brands.map(b => b.brand + '/' + b.version).join(',') : null,
    uadPresent: !!uad,
    uadPlatform: uad ? uad.platform : null,
    highEntropy: highEntropy,
    nativeToString: nativeOk,
    canvasHash: hashString(String.fromCharCode.apply(null, ctx.getImageData(0, 0, 220, 60).data)),
    dataUrlHash: hashString(canvas.toDataURL()),
    pluginsLength: navigator.plugins ? navigator.plugins.length : 0,
    pluginNames: navigator.plugins ? Array.from(navigator.plugins).map(p => p.name).join(',') : '',
    pdfViewerEnabled: !!navigator.pdfViewerEnabled,
    innerW: window.innerWidth,
    innerH: window.innerHeight,
    outerW: window.outerWidth,
    outerH: window.outerHeight,
    earlyUserAgent: typeof window.__EARLY_UA__ === 'string' ? window.__EARLY_UA__ : null,
    geoLat: geo ? geo[0] : null,
    geoLon: geo ? geo[1] : null
  };
})()
"""


class _ProbeServer:
    """Tiny local server: serves a page and records the request headers."""

    def __init__(self) -> None:
        self.headers: Dict[str, str] = {}
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "_ProbeServer":
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:  # noqa: D401 - silence
                return

            def do_GET(self) -> None:
                outer.headers = {k.lower(): v for k, v in self.headers.items()}
                body = (
                    b"<!doctype html><html><head><meta charset='utf-8'>"
                    b"<script>window.__EARLY_UA__ = navigator.userAgent;</script>"
                    b"<title>fp-spoof probe</title></head><body>"
                    b"<canvas width='220' height='60'></canvas></body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                # Chromium sends the rest of its client hints only once a site
                # opts in, so a probe that asks for none of them cannot see the
                # ones a detector site asks for: browserleaks read a Safari
                # persona with Sec-CH-DPR, Sec-CH-Viewport-Width and
                # Sec-CH-Prefers-Color-Scheme arriving after this page had
                # reported nothing. Ask for the whole set, the way a
                # fingerprint test does.
                self.send_header("Accept-CH", ", ".join(ACCEPT_CH_HINTS))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    @property
    def url(self) -> str:
        # Not an assert: `python -O` would strip it and leave an AttributeError.
        if self._httpd is None:
            raise LaunchError("the verification probe server is not running")
        host, port = self._httpd.server_address[:2]
        return "http://%s:%d/" % (host, port)

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


def _check(name: str, expected: Any, actual: Any) -> Dict[str, Any]:
    """Compare two observations, tolerating int/float rendering differences."""
    ok = str(expected) == str(actual)
    if not ok and isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        ok = float(expected) == float(actual)
    return {"name": name, "expected": expected, "actual": actual, "ok": ok}


def verify_persona(
    persona: Dict[str, Any],
    chrome: Optional[str] = None,
    headless: bool = True,
    other_persona: Optional[Dict[str, Any]] = None,
    extension: Optional[str] = None,
    proxy: Optional[Dict[str, Any]] = None,
    tls: bool = False,
    tls_fingerprint: Optional[str] = None,
) -> Dict[str, Any]:
    """Apply ``persona`` in a real browser and compare observed vs expected."""
    server = _ProbeServer().start()
    checks: List[Dict[str, Any]] = []
    try:
        session = launch(persona, url=server.url, headless=headless, chrome=chrome,
                         extension=extension, proxy=proxy or persona.get("proxy"),
                         tls=tls, tls_fingerprint=tls_fingerprint)
        try:
            if extension:
                # Give the service worker a moment to install its DNR header
                # rules, then re-request so the captured headers reflect them.
                time.sleep(1.5)
                session.goto(server.url)
            observed = session.evaluate(PROBE_JS)
            repeat = session.evaluate(PROBE_JS)
            session.reload()
            after_reload = session.evaluate(PROBE_JS)
        finally:
            session.close()

        headers = dict(server.headers)
    finally:
        server.stop()

    if not isinstance(observed, dict):
        raise LaunchError("probe returned no data (got %r)" % (observed,))

    uad = persona.get("userAgentData") or {}
    languages = persona.get("languagesZ") or []

    checks.append(_check("http user-agent", persona.get("ua"), headers.get("user-agent")))
    checks.append(_check("navigator.userAgent", persona.get("ua"), observed.get("ua")))
    checks.append(_check("navigator.platform", persona.get("platformKey"), observed.get("platform")))
    checks.append(_check("hardwareConcurrency", persona.get("hardwareConcurrency"), observed.get("hardwareConcurrency")))
    checks.append(_check("deviceMemory", persona.get("deviceMemory"), observed.get("deviceMemory")))
    checks.append(_check("languages", ",".join(languages), observed.get("languages")))
    checks.append(_check("Intl resolved locale", languages[0] if languages else None,
                        observed.get("resolvedLocale")))
    checks.append(_check("maxTouchPoints", persona.get("maxTouchPoints"), observed.get("maxTouchPoints")))
    checks.append(_check("webdriver flag", False, observed.get("webdriver")))
    checks.append(_check("screen.width", persona.get("screenX"), observed.get("screenW")))
    checks.append(_check("screen.height", persona.get("screenY"), observed.get("screenH")))
    checks.append(_check("screen.availHeight", persona.get("availY"), observed.get("availH")))
    checks.append(_check("devicePixelRatio", persona.get("pixelRatio"), observed.get("dpr")))
    checks.append(_check("timezone", persona.get("timezone"), observed.get("timezone")))
    checks.append(_check("webgl vendor", persona.get("webglVendor"), observed.get("glVendor")))
    checks.append(_check("webgl renderer", persona.get("webglRenderer"), observed.get("glRenderer")))
    checks.append(_check("plugins.length", len(persona.get("plugins") or ()), observed.get("pluginsLength")))
    checks.append(_check("native toString", True, observed.get("nativeToString")))

    expected_geo = persona.get("geo") or {}
    if expected_geo:
        checks.append(_check(
            "geolocation latitude",
            round(float(expected_geo.get("latitude")), 4),
            None if observed.get("geoLat") is None else round(float(observed["geoLat"]), 4),
        ))
        checks.append(_check(
            "geolocation longitude",
            round(float(expected_geo.get("longitude")), 4),
            None if observed.get("geoLon") is None else round(float(observed["geoLon"]), 4),
        ))

    if extension:
        # The probe page records navigator.userAgent from the first inline
        # <script> in <head>. Only a document_start content script beats it.
        checks.append(_check(
            "UA at document_start", persona.get("ua"), observed.get("earlyUserAgent")
        ))

    # Client hints exist only in Chromium, both as a header and as
    # ``navigator.userAgentData``. A Safari or Firefox persona has neither, so
    # absence is what gets asserted; asserting it is what catches this Chrome's
    # own hint left behind.
    expects_hints = sends_client_hints(persona)

    brand_string = ",".join("%s/%s" % (b.get("brand"), b.get("version")) for b in uad.get("brands") or [])
    if brand_string and expects_hints:
        checks.append(_check("userAgentData.brands", brand_string, observed.get("uadBrands")))
    if uad.get("platformVersion") and expects_hints:
        expected_high = "|".join([
            str(uad.get("architecture") or "x86"),
            str(uad.get("bitness") or "64"),
            str(uad.get("platformVersion")),
            str(persona.get("version") or ""),
        ])
        checks.append(_check("high entropy values", expected_high, observed.get("highEntropy")))

    # Chrome sends these on secure origins (127.0.0.1 counts); Safari and
    # Firefox send none.
    checks.append(_check(
        "sec-ch-ua header",
        "present" if expects_hints else "absent",
        # Presence by name, not by value: an empty brand list still made Chrome
        # send `sec-ch-ua: ""`, which a truthiness test read as absent.
        "present" if "sec-ch-ua" in headers else "absent",
    ))
    if expects_hints and headers.get("sec-ch-ua") and uad.get("brands"):
        brands = uad["brands"]
        checks.append(_check(
            "sec-ch-ua content",
            "yes",
            "yes" if any(b.get("brand") in headers["sec-ch-ua"] for b in brands) else "no",
        ))
    if not expects_hints:
        checks.append(_check(
            "navigator.userAgentData",
            "absent",
            "absent" if not observed.get("uadPresent") else "present",
        ))
        leaked = sorted(name for name in headers if _is_hint_header(name))
        checks.append(_check("client hint headers", "absent", ", ".join(leaked) or "absent"))

    # Deterministic canvas noise: same persona must yield the same pixels on
    # repeated reads and across reloads.
    checks.append(_check("canvas stable (repeat)", observed.get("canvasHash"), repeat.get("canvasHash")))
    checks.append(_check("canvas stable (reload)", observed.get("canvasHash"), after_reload.get("canvasHash")))
    checks.append(_check("dataURL stable", observed.get("dataUrlHash"), repeat.get("dataUrlHash")))
    checks.append(_check("audio stable (repeat)", observed.get("audioHash"), repeat.get("audioHash")))
    checks.append(_check("audio stable (reload)", observed.get("audioHash"), after_reload.get("audioHash")))

    if other_persona:
        other_server = _ProbeServer().start()
        try:
            other = launch(other_persona, url=other_server.url, headless=headless, chrome=chrome,
                           extension=extension, proxy=other_persona.get("proxy"),
                           tls=tls, tls_fingerprint=tls_fingerprint)
            try:
                other_observed = other.evaluate(PROBE_JS)
            finally:
                other.close()
        finally:
            other_server.stop()
        if isinstance(other_observed, dict):
            checks.append(_check(
                "canvas differs per persona",
                "different",
                "different" if other_observed.get("canvasHash") != observed.get("canvasHash") else "same",
            ))
            checks.append(_check(
                "audio differs per persona",
                "different",
                "different" if other_observed.get("audioHash") != observed.get("audioHash") else "same",
            ))

    # Cross-field rules read only what the browser reported, so they hold (or
    # fail) in both launcher and extension mode: two fields can each match the
    # persona and still describe a device no engine produces.
    from launcher.plausibility import rows as plausibility_rows

    plausible = plausibility_rows(observed)
    return {
        "persona": {k: v for k, v in persona.items() if k in ("browser", "platform", "version", "ua")},
        "checks": checks,
        "plausibility": plausible,
        "observed": observed,
        "headers": {k: v for k, v in headers.items()
                    if k.startswith("sec-ch-") or k in ("user-agent", "accept-language")},
        "passed": all(c["ok"] for c in checks) and all(row["ok"] for row in plausible),
    }
