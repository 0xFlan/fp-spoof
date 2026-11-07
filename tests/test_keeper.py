"""The keeper that holds a browsing session's persona between commands.

``fps browse`` runs one command per process, and emulation belongs to the
session that sent it, so a page computing after a command returns used to read
the stock browser.  These tests pin the keeper's rules with a fake client, and
one live test proves the persona is still there for a timer that fires after the
command's socket has closed.
"""

from __future__ import annotations

import json
import random
import shutil
import time

import pytest

from launcher import browse, keeper
from launcher.launch import chrome_path
from launcher.ws import WebSocketError

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"


class FakeCDP:
    """The shape the keeper uses: ``call``, ``poll``, ``evaluate``, ``listener``."""

    def __init__(self, ua: str = UA, events=None, fail=()):
        self.ua = ua
        self.events = list(events or [])
        self.calls = []
        self.fail = set(fail)

    def call(self, method, params=None, timeout=30.0, session_id=None):
        if method in self.fail:
            raise WebSocketError("%s failed" % method)
        self.calls.append((method, params or {}, session_id))
        return {}

    def poll(self, timeout=0.2):
        return self.events.pop(0) if self.events else None

    def evaluate(self, expression, session_id=None, await_promise=False):
        self.calls.append(("Runtime.evaluate", {"expression": expression}, session_id))
        if expression == keeper.CHECK_JS:
            return self.ua
        return {"context": "function c() {}", "time": "function t() {}"}

    def applied(self):
        return [call for call in self.calls if call[0] == "Emulation.setUserAgentOverride"]


def attached(kind, session):
    return {
        "method": "Target.attachedToTarget",
        "params": {
            "sessionId": session,
            "waitingForDebugger": True,
            "targetInfo": {"type": kind, "targetId": "t-" + session},
        },
    }


PERSONA = {"ua": UA, "languagesZ": ["en-US", "en"], "platformKey": "MacIntel", "seed": 3}


def test_the_keeper_applies_once_and_then_leaves_a_matching_page_alone():
    cdp = FakeCDP()
    k = keeper.Keeper(cdp, PERSONA, "window.__FPS_PERSONA__ = {};")
    k.install()
    assert k.applied is True
    assert len(cdp.applied()) == 1

    # Two ticking intervals with the page still reporting the persona: no
    # second apply, which is what keeps it out of a command's way.
    for step in (1.0, 2.0):
        k.tick(now=step)
    assert len(cdp.applied()) == 1


def test_the_keeper_puts_the_persona_back_when_the_page_loses_it():
    cdp = FakeCDP()
    k = keeper.Keeper(cdp, PERSONA, "x")
    k.install()
    # What a page sees once the command that applied it has closed its socket.
    cdp.ua = "Mozilla/5.0 (Macintosh) HeadlessChrome/156.0.0.0"
    assert k.tick(now=5.0) is True
    assert len(cdp.applied()) == 2


def test_an_apply_a_command_is_holding_is_retried_not_fatal():
    """Chrome rejects a second locale override; the keeper waits its turn."""
    cdp = FakeCDP(fail={"Emulation.setLocaleOverride"})
    k = keeper.Keeper(cdp, PERSONA, "x")
    assert k.install() == 0
    assert k.applied is False
    assert k.tick(now=1.0) is False
    assert k.applied is False
    cdp.fail.clear()
    assert k.tick(now=2.0) is True
    assert k.applied is True


def test_a_worker_target_is_configured_while_the_keeper_runs():
    cdp = FakeCDP(events=[attached("service_worker", "sw1")])
    k = keeper.Keeper(cdp, PERSONA, "x")
    k.install()
    assert k.workers.configured == 1
    assert any(call[0] == "Runtime.runIfWaitingForDebugger" and call[2] == "sw1"
               for call in cdp.calls)


def test_a_command_knows_whether_a_keeper_holds_the_session():
    import os

    assert browse._keeper_alive({"keeper_pid": os.getpid()}) is True
    assert browse._keeper_alive({"keeper_pid": 999999}) is False
    assert browse._keeper_alive({}) is False


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.mark.skipif(chrome_path() is None or shutil.which("python3") is None,
                    reason="needs a Chromium-family browser")
def test_the_keeper_holds_the_persona_for_code_that_runs_after_a_command(home):
    """A timer set by one command fires while nothing is attached; it still
    reads the persona, and a later command does not have to apply it again."""
    from fpr.fingerprint import gen

    persona = gen(random.Random(7), "chrome", "mac")
    persona["name"] = "keeper-live"
    browse.open_session("hold", persona, headless=True,
                        url="data:text/html,<title>hold</title><h1>hold</h1>")
    try:
        deadline = time.time() + 15
        while time.time() < deadline and not browse._keeper_alive(browse.load_state("hold")):
            time.sleep(0.2)
        assert browse._keeper_alive(browse.load_state("hold")), "the keeper did not start"

        browse.evaluate(
            "hold",
            "setTimeout(() => { window.__late = navigator.userAgent; }, 1500); true",
        )
        # The command's socket is closed by now; the timer fires with nothing
        # attached, which is exactly the gap this closes.
        time.sleep(3.0)
        seen = json.loads(browse.evaluate(
            "hold", "JSON.stringify({late: window.__late, now: navigator.userAgent})",
        )["value"])
    finally:
        browse.close_session("hold", purge=True)
    assert seen["late"] == persona["ua"], seen
    assert seen["now"] == persona["ua"], seen
