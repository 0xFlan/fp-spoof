"""Drive the real persona GUI, then prove the page changed and persisted.

This is not a DOM assertion test. It opens the extension's popup and full-tab
editor in Chrome, changes controls through their real event handlers, saves
through the extension's own worker path, and reads the resulting page with the
same ``PROBE_JS`` used by ``fps verify``. It then closes the browser, reopens
the same profile, and compares the page and the stored persona again.

Run manually:

    .venv/bin/python tools/gui_controls_roundtrip.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from launcher.launch import PROBE_JS, chrome_path, launch

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "extension"

PAGE = b"""<!doctype html><html><head><meta charset='utf-8'>
<script>window.__EARLY_GUI_UA__ = navigator.userAgent;</script>
<title>Facet GUI probe</title></head><body><canvas id='c' width='200' height='60'></canvas>
</body></html>"""


class ProbeServer:
    """Serve one page through the extension, recording no network identity."""

    def __init__(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(PAGE)))
                self.end_headers()
                self.wfile.write(PAGE)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_port
        self.url = "http://127.0.0.1:%d/" % self.port
        self.thread = __import__("threading").Thread(
            target=self.httpd.serve_forever, daemon=True
        )

    def __enter__(self) -> "ProbeServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class ExtensionPage:
    """A real extension page at its own CDP target."""

    def __init__(self, session: Any, path: str, ready: str) -> None:
        self.session = session
        target = session.cdp.call("Target.createTarget", {"url": "about:blank"})
        self.target_id = target["targetId"]
        self.sid = session.cdp.call(
            "Target.attachToTarget",
            {"targetId": self.target_id, "flatten": True},
        )["sessionId"]
        session.cdp.call("Page.enable", {}, session_id=self.sid)
        session.cdp.call("Runtime.enable", {}, session_id=self.sid)
        url = "chrome-extension://%s/%s" % (session.extension_id, path)
        session.cdp.call("Page.navigate", {"url": url}, session_id=self.sid)
        self.wait_ready(ready)

    def eval(self, expression: str) -> Any:
        return self.session.cdp.evaluate(
            expression, session_id=self.sid, await_promise=True
        )

    def wait_ready(self, selector: str, timeout: float = 20.0) -> None:
        if not self.wait(
            "document.readyState === 'complete' && !!document.querySelector(%s)"
            % json.dumps(selector),
            timeout,
        ):
            raise RuntimeError("extension page never reached %s" % selector)

    def wait(self, expression: str, timeout: float = 15.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.eval(expression):
                    return True
            except Exception:
                pass
            time.sleep(0.2)
        return False

    def set_value(self, selector: str, value: Any) -> None:
        self.eval(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) throw new Error('missing %s');"
            " el.value = %s;"
            " el.dispatchEvent(new Event('input', {bubbles: true}));"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return true; })()"
            % (json.dumps(selector), selector, json.dumps(str(value)))
        )

    def set_checked(self, selector: str, checked: bool) -> None:
        self.eval(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) throw new Error('missing %s');"
            " el.checked = %s;"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return true; })()"
            % (json.dumps(selector), selector, "true" if checked else "false")
        )

    def click(self, selector: str) -> None:
        self.eval(
            "(() => { const el = document.querySelector(%s);"
            " if (!el) throw new Error('missing %s');"
            " el.click(); return true; })()"
            % (json.dumps(selector), selector)
        )

    def close(self) -> None:
        try:
            self.session.cdp.call("Target.closeTarget", {"targetId": self.target_id})
        except Exception:
            pass

    def resolve(self) -> Dict[str, Any]:
        return self.eval(
            """(async () => {
              const schema = await import(chrome.runtime.getURL('src/schema.js'));
              const stored = await chrome.storage.local.get(null);
              const mirror = await (await fetch(chrome.runtime.getURL('personas.json'))).json();
              const name = schema.effectiveActive(stored, mirror);
              const base = mirror.personas[name];
              return {
                name,
                active: stored.active || null,
                persona: schema.mergePersona(base, (stored.overrides || {})[name]),
                stored: {
                  active: stored.active || null,
                  overrides: stored.overrides || {},
                  locks: stored.locks || []
                }
              };
            })()"""
        )

    def save(self) -> None:
        self.eval(
            "(() => { const b = document.querySelector('#save');"
            " if (!b || b.disabled) throw new Error('save disabled');"
            " document.querySelector('#status').textContent = '';"
            " b.click(); return true; })()"
        )
        if not self.wait(
            "document.querySelector('#status').textContent.includes('Saved')", 15
        ):
            raise RuntimeError("Save did not complete: %s" % self.eval(
                "document.querySelector('#status').textContent"
            ))


def wait_page_ua(session: Any, url: str, expected: str, attempts: int = 5) -> Dict[str, Any]:
    """Navigate until the extension has applied the resolved persona."""
    last: Dict[str, Any] = {}
    for _ in range(attempts):
        session.goto(url)
        time.sleep(0.8)
        last = session.evaluate(PROBE_JS)
        if isinstance(last, dict) and last.get("ua") == expected:
            return last
        session.reload()
        time.sleep(0.8)
        last = session.evaluate(PROBE_JS)
        if isinstance(last, dict) and last.get("ua") == expected:
            return last
    return last


def check_observed(persona: Dict[str, Any], observed: Dict[str, Any]) -> list[str]:
    problems: list[str] = []
    expected = {
        "ua": persona.get("ua"),
        "screenW": persona.get("screenX"),
        "screenH": persona.get("screenY"),
        "availH": persona.get("availY"),
        "dpr": persona.get("pixelRatio"),
        "hardwareConcurrency": persona.get("hardwareConcurrency"),
        "deviceMemory": persona.get("deviceMemory"),
        "languages": ",".join(persona.get("languagesZ") or []),
        "resolvedLocale": (persona.get("languagesZ") or [None])[0],
        "timezone": persona.get("timezone"),
        "glVendor": persona.get("webglVendor"),
        "glRenderer": persona.get("webglRenderer"),
    }
    for key, value in expected.items():
        actual = observed.get(key)
        if isinstance(value, (int, float)) and isinstance(actual, (int, float)):
            if float(value) != float(actual):
                problems.append("%s expected %r, got %r" % (key, value, actual))
        elif str(value) != str(actual):
            problems.append("%s expected %r, got %r" % (key, value, actual))
    geo = persona.get("geo") or {}
    if geo:
        for key, expected_key in (("geoLat", "latitude"), ("geoLon", "longitude")):
            actual = observed.get(key)
            if actual is None or abs(float(actual) - float(geo[expected_key])) > 0.0001:
                problems.append("%s expected %r, got %r" % (
                    key, geo[expected_key], actual
                ))
    if not observed.get("canvasHash"):
        problems.append("canvasHash is empty")
    if not observed.get("audioHash"):
        problems.append("audioHash is empty")
    return problems


def main() -> int:
    binary = chrome_path()
    if not binary:
        print("SKIP: no Chromium-family browser installed")
        return 0

    profile = tempfile.mkdtemp(prefix="facet-gui-profile-")
    server = ProbeServer()
    first = second = None
    pages: list[ExtensionPage] = []
    try:
        with server:
            first = launch(
                # The extension, not the launcher, is the subject here. The
                # launcher still creates the clean profile and mounts it.
                {"languagesZ": ["en-US"], "ua": "Mozilla/5.0", "name": "gui-test"},
                url="about:blank",
                headless=True,
                chrome=binary,
                extension=str(EXTENSION),
                profile_dir=profile,
                keep_profile=True,
                apply_persona=False,
            )
            if not first.extension_id:
                print("SKIP: Chrome did not mount the extension: %s"
                      % first.extension_error)
                return 0

            popup = ExtensionPage(first, "src/popup.html", "#personas")
            pages.append(popup)
            values = popup.eval(
                "[...document.querySelectorAll('#personas option')]"
                ".map((o) => o.value).filter(Boolean)"
            )
            if len(values) < 2:
                print("FAIL: need at least two generated personas")
                return 1
            target_name = "chrome-mac-0000"
            if target_name not in values:
                target_name = values[1]
            popup.set_value("#personas", target_name)
            if not popup.wait(
                "(async () => (await chrome.storage.local.get('active')).active === %s)()"
                % json.dumps(target_name), 15
            ):
                print("FAIL: popup selection did not write the active slot")
                return 1
            print("active selected through popup:", target_name)
            popup.close()
            pages.remove(popup)

            options = ExtensionPage(first, "src/options.html", "#screenX")
            pages.append(options)
            if not options.wait(
                "document.querySelector('#ap-name').textContent === %s"
                % json.dumps(target_name), 15
            ):
                print("FAIL: editor did not resolve the selected persona")
                return 1
            baseline = options.resolve()
            print("resolved active:", baseline["name"])
            base_persona = baseline["persona"]

            # A deliberately impossible desktop DPR must be rejected visibly,
            # not merely warned about. The save button is the gate that proves
            # the quick and advanced paths share one coherence rule.
            options.set_value("#pixelRatio", 3)
            if not options.wait("document.querySelector('#save').disabled === true", 10):
                print("FAIL: incoherent DPR did not disable Save")
                return 1
            banner = options.eval("document.querySelector('#banner').textContent")
            if "pixelRatio" not in banner and "pixel ratio" not in banner.lower():
                print("FAIL: incoherent DPR was not named in the banner: %r" % banner)
                return 1
            print("coherence blocked an impossible DPR:", banner.strip())
            options.set_value("#pixelRatio", base_persona.get("pixelRatio", 1))
            if not options.wait("document.querySelector('#save').disabled === false", 10):
                print("FAIL: Save did not recover after restoring the DPR")
                return 1

            # The editor rail selects for editing. The explicit button must be
            # the thing that changes the active slot, and the page must change.
            other_name = next((value for value in values if value != target_name), None)
            if not other_name:
                print("FAIL: no second persona for the active-slot check")
                return 1
            options.eval(
                "(() => { const row = [...document.querySelectorAll('.device')]"
                ".find((node) => node.querySelector('small').textContent.includes(%s));"
                " if (!row) throw new Error('row missing'); row.click(); return true; })()"
                % json.dumps(other_name)
            )
            if not options.wait("document.querySelector('#activate').disabled === false", 8):
                print("FAIL: editor did not enable Use for spoofing")
                return 1
            options.click("#activate")
            if not options.wait(
                "(async () => (await chrome.storage.local.get('active')).active === %s)()"
                % json.dumps(other_name), 12
            ):
                print("FAIL: Use for spoofing did not change the active slot")
                return 1
            other_persona = options.resolve()["persona"]
            other_observed = wait_page_ua(first, server.url, other_persona["ua"])
            if other_observed.get("ua") != other_persona["ua"]:
                print("FAIL: editor active-slot selection did not reach the page")
                return 1
            options.eval(
                "(() => { const row = [...document.querySelectorAll('.device')]"
                ".find((node) => node.querySelector('small').textContent.includes(%s));"
                " if (!row) throw new Error('target row missing'); row.click(); return true; })()"
                % json.dumps(target_name)
            )
            options.click("#activate")
            if not options.wait(
                "(async () => (await chrome.storage.local.get('active')).active === %s)()"
                % json.dumps(target_name), 12
            ):
                print("FAIL: could not return to the target persona")
                return 1
            if options.resolve()["persona"] != base_persona:
                print("FAIL: switching away and back changed the persona")
                return 1
            print("active-slot button observed on page:", other_observed.get("ua"))

            observed = wait_page_ua(first, server.url, base_persona["ua"])
            problems = check_observed(base_persona, observed)
            if problems:
                print("FAIL: baseline page does not match the resolved persona:")
                for problem in problems:
                    print("  -", problem)
                return 1
            print("baseline observed:", json.dumps({
                "ua": observed.get("ua"),
                "screen": [observed.get("screenW"), observed.get("screenH")],
                "dpr": observed.get("dpr"),
                "locale": observed.get("resolvedLocale"),
                "timezone": observed.get("timezone"),
                "canvas": observed.get("canvasHash"),
                "audio": observed.get("audioHash"),
            }, ensure_ascii=False))

            # Screen + DPR.
            options.set_value("#screenX", 1920)
            options.set_value("#screenY", 1080)
            options.set_value("#pixelRatio", 2)
            options.save()
            screen_persona = options.resolve()["persona"]
            screen_observed = wait_page_ua(first, server.url, screen_persona["ua"])
            problems = check_observed(screen_persona, screen_observed)
            if problems:
                print("FAIL: screen/DPR controls did not reach the page:")
                for problem in problems:
                    print("  -", problem)
                return 1
            if screen_observed.get("screenW") == observed.get("screenW") and \
                    screen_observed.get("dpr") == observed.get("dpr"):
                print("FAIL: screen/DPR controls did not change observed values")
                return 1

            # Cores/memory and GPU.
            options.set_value("#hardwareConcurrency", 16)
            # The memory select only offers rungs the persona's build can report,
            # so pick the largest one the control actually has rather than
            # assuming a value the engine would never produce.
            memory_values = options.eval(
                "[...document.querySelectorAll('#deviceMemory option')].map((o) => o.value).filter((v) => v !== '')"
            )
            current_memory = options.eval("document.querySelector('#deviceMemory').value")
            memory_target = next((value for value in reversed(memory_values)
                                  if value != current_memory), None)
            if memory_target:
                options.set_value("#deviceMemory", memory_target)
            gpu_values = options.eval(
                "[...document.querySelectorAll('#webglRenderer option')].map((o) => o.value)"
            )
            current_gpu = options.eval("document.querySelector('#webglRenderer').value")
            gpu_target = next((value for value in gpu_values if value != current_gpu), None)
            if gpu_target:
                options.set_value("#webglRenderer", gpu_target)
            options.save()
            hardware_persona = options.resolve()["persona"]
            hardware_observed = wait_page_ua(first, server.url, hardware_persona["ua"])
            problems = check_observed(hardware_persona, hardware_observed)
            if problems:
                print("FAIL: hardware/GPU controls did not reach the page:")
                for problem in problems:
                    print("  -", problem)
                return 1
            if hardware_observed.get("hardwareConcurrency") == screen_observed.get(
                    "hardwareConcurrency"):
                print("FAIL: hardware controls did not change observed values")
                return 1
            if gpu_target and hardware_observed.get("glRenderer") == screen_observed.get(
                    "glRenderer"):
                print("FAIL: GPU control did not change the observed renderer")
                return 1

            # Location, timezone, and locale together.
            options.set_value("#geo-place", "Asia/Tokyo")
            options.set_value("#language-add", "ja-JP")
            options.click("#language-push")
            options.wait(
                "[...document.querySelectorAll('#languages li')]"
                ".some((li) => li.textContent.includes('ja-JP'))", 10
            )
            options.eval(
                "(() => { const li = [...document.querySelectorAll('#languages li')]"
                ".find((node) => node.textContent.includes('ja-JP'));"
                " if (!li) throw new Error('ja-JP missing');"
                " li.querySelector('.tag-button').click(); return true; })()"
            )
            options.save()
            locale_persona = options.resolve()["persona"]
            locale_observed = wait_page_ua(first, server.url, locale_persona["ua"])
            problems = check_observed(locale_persona, locale_observed)
            if problems:
                print("FAIL: location/locale controls did not reach the page:")
                for problem in problems:
                    print("  -", problem)
                return 1
            for key, expected in (("timezone", "Asia/Tokyo"),
                                  ("resolvedLocale", "ja-JP"),
                                  ("languages", "ja-JP,de-DE,de,en")):
                if locale_observed.get(key) != expected:
                    print("FAIL: %s expected %r, got %r"
                          % (key, expected, locale_observed.get(key)))
                    return 1
            if abs(float(locale_observed.get("geoLat") or 0) - 35.6895) > 0.01:
                print("FAIL: Tokyo latitude did not reach geolocation")
                return 1

            # Deterministic noise seeds.
            options.set_value("#canvasSeed", 1111111)
            options.set_value("#audioSeed", 2222222)
            options.save()
            noise_persona = options.resolve()["persona"]
            noise_observed = wait_page_ua(first, server.url, noise_persona["ua"])
            problems = check_observed(noise_persona, noise_observed)
            if problems:
                print("FAIL: noise controls did not reach the page:")
                for problem in problems:
                    print("  -", problem)
                return 1
            repeat = first.evaluate(PROBE_JS)
            first.reload()
            time.sleep(0.5)
            after_reload = first.evaluate(PROBE_JS)
            if repeat.get("canvasHash") != noise_observed.get("canvasHash"):
                print("FAIL: canvas noise is not stable on repeat")
                return 1
            if after_reload.get("canvasHash") != noise_observed.get("canvasHash"):
                print("FAIL: canvas noise is not stable after reload")
                return 1
            if repeat.get("audioHash") != noise_observed.get("audioHash"):
                print("FAIL: audio noise is not stable on repeat")
                return 1
            if after_reload.get("audioHash") != noise_observed.get("audioHash"):
                print("FAIL: audio noise is not stable after reload")
                return 1
            if noise_observed.get("canvasHash") == screen_observed.get("canvasHash"):
                print("FAIL: canvas seed change did not change the hash")
                return 1

            # Visible randomize scope: only Noise is selected.
            options.set_checked("#roll-screen", False)
            options.set_checked("#roll-hardware", False)
            options.set_checked("#roll-gpu", False)
            options.set_checked("#roll-noise", True)
            before_random = options.resolve()["persona"]
            options.click("#roll-selected")
            options.wait(
                "document.querySelector('#randomize-status').textContent.includes('noise')",
                10,
            )
            options.save()
            random_persona = options.resolve()["persona"]
            if random_persona.get("screenX") != before_random.get("screenX") or \
                    random_persona.get("hardwareConcurrency") != before_random.get(
                        "hardwareConcurrency"):
                print("FAIL: scoped randomize changed an unchecked group")
                return 1
            random_observed = wait_page_ua(first, server.url, random_persona["ua"])
            if random_observed.get("canvasHash") == noise_observed.get("canvasHash"):
                print("FAIL: selected noise shuffle did not change canvas output")
                return 1

            # WebRTC leak guard is a real persona field. Use a local proxy so
            # the browser-level policy can be read back from the worker.
            options.set_value("#proxy-mode", "fixed_servers")
            options.set_value("#proxy-scheme", "http")
            options.set_value("#proxy-host", "127.0.0.1")
            options.set_value("#proxy-port", server.port)
            options.click("#proxy-apply")
            options.save()
            options.set_value("#webrtc-policy", "off")
            options.save()
            off_persona = options.resolve()["persona"]
            if off_persona.get("webrtcPolicy") != "off":
                print("FAIL: WebRTC guard did not persist off")
                return 1
            off_policy = first.evaluate_extension(
                "(async () => (await chrome.privacy.network"
                ".webRTCIPHandlingPolicy.get({})).value)()"
            )
            if off_policy != "default":
                print("FAIL: WebRTC off did not change the browser policy: %r"
                      % (off_policy,))
                return 1
            options.set_value("#webrtc-policy", "filter")
            options.save()
            filter_policy = first.evaluate_extension(
                "(async () => (await chrome.privacy.network"
                ".webRTCIPHandlingPolicy.get({})).value)()"
            )
            if filter_policy != "disable_non_proxied_udp":
                print("FAIL: WebRTC filter did not set the proxy policy: %r"
                      % (filter_policy,))
                return 1
            # Leave the persona on the OS route for the final page and restart.
            options.click("#proxy-clear")
            options.save()
            final_persona = options.resolve()["persona"]
            if final_persona.get("webrtcPolicy") != "filter":
                print("FAIL: WebRTC guard did not persist filter")
                return 1
            final_observed = wait_page_ua(first, server.url, final_persona["ua"])
            problems = check_observed(final_persona, final_observed)
            if problems:
                print("FAIL: final page does not match the saved persona:")
                for problem in problems:
                    print("  -", problem)
                return 1
            print("final observed:", json.dumps({
                "screen": [final_observed.get("screenW"),
                           final_observed.get("screenH")],
                "dpr": final_observed.get("dpr"),
                "cores": final_observed.get("hardwareConcurrency"),
                "memory": final_observed.get("deviceMemory"),
                "timezone": final_observed.get("timezone"),
                "locale": final_observed.get("resolvedLocale"),
                "gpu": final_observed.get("glRenderer"),
                "canvas": final_observed.get("canvasHash"),
                "audio": final_observed.get("audioHash"),
                "webrtc": final_persona.get("webrtcPolicy"),
            }, ensure_ascii=False))

            saved = {
                "active": final_persona.get("name") or target_name,
                "persona": final_persona,
                "observed": final_observed,
            }
            options.close()
            pages.remove(options)
            first.close()
            first = None
            time.sleep(0.8)

            # Browser restart with the same profile. The extension must read
            # the same active slot and overrides from chrome.storage.local.
            second = launch(
                {"languagesZ": ["en-US"], "ua": "Mozilla/5.0", "name": "gui-test"},
                url="about:blank",
                headless=True,
                chrome=binary,
                extension=str(EXTENSION),
                profile_dir=profile,
                keep_profile=True,
                apply_persona=False,
            )
            if not second.extension_id:
                print("SKIP: Chrome did not mount the extension after restart: %s"
                      % second.extension_error)
                return 0
            reopened = ExtensionPage(second, "src/options.html", "#screenX")
            pages.append(reopened)
            if not reopened.wait(
                "document.querySelector('#ap-name').textContent === %s"
                % json.dumps(saved["active"]), 15
            ):
                print("FAIL: active persona did not survive restart")
                return 1
            after_restart = reopened.resolve()
            if after_restart["persona"] != saved["persona"]:
                print("FAIL: saved overrides did not survive restart")
                print("before:", json.dumps(saved["persona"], sort_keys=True)[:500])
                print("after: ", json.dumps(after_restart["persona"], sort_keys=True)[:500])
                return 1
            restart_observed = wait_page_ua(
                second, server.url, saved["persona"]["ua"]
            )
            problems = check_observed(saved["persona"], restart_observed)
            if problems:
                print("FAIL: page after restart does not match persisted persona:")
                for problem in problems:
                    print("  -", problem)
                return 1
            if restart_observed.get("canvasHash") != saved["observed"].get("canvasHash"):
                print("FAIL: canvas hash changed across browser restart")
                return 1
            print("restart observed canvas/audio:",
                  restart_observed.get("canvasHash"), restart_observed.get("audioHash"))
            print("RESULT: PASS")
            return 0
    except Exception as exc:  # noqa: BLE001 - this is the command's report
        print("FAIL:", type(exc).__name__, exc)
        return 1
    finally:
        for page in pages:
            page.close()
        if first is not None:
            first.close()
        if second is not None:
            second.close()
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
