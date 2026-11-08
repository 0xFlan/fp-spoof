"""The keeper that holds a browsing session's persona between commands.

``fps browse`` runs one command per process, and emulation belongs to the
session that sent it, so a page computing after a command returns used to read
the stock browser.  These tests pin the keeper's rules with a fake client, and
one live test proves the persona is still there for a timer that fires after the
command's socket has closed.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import time

import pytest

from launcher import browse, keeper
from launcher.launch import chrome_path
from launcher.ws import WebSocketError

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"


class FakeCDP:
    """The shape the keeper uses: ``call``, ``poll``, ``evaluate``, ``listener``."""

    def __init__(self, ua: str = UA, events=None, fail=()):
        self.events = list(events or [])
        self.calls = []
        self.fail = set(fail)
        # What the page reports with the persona in place.  The keeper holds this
        # reading and re-applies when the page stops matching it.
        self.reading = {
            "ua": ua,
            "tz": "America/Denver",
            "screen": [1600, 900],
            "avail": [1600, 875],
            "inner": [1600, 813],
            "dpr": 1,
        }

    @property
    def ua(self):
        return self.reading["ua"]

    @ua.setter
    def ua(self, value):
        self.reading["ua"] = value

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
            return json.dumps(self.reading)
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


def test_a_lost_viewport_is_restored_even_with_the_user_agent_still_in_place():
    """Clearing the metrics override leaves the user agent alone.

    Measured on a session: `Emulation.clearDeviceMetricsOverride` took the
    emulated viewport away and `navigator.userAgent` still read the persona, so a
    keeper that only compared user agents reported a page that measured the host
    window as fine.  The reading it holds now includes the viewport.
    """
    cdp = FakeCDP()
    k = keeper.Keeper(cdp, PERSONA, "x")
    k.install()
    held = dict(cdp.reading)
    cdp.reading["inner"] = [1600, 900]
    cdp.reading["avail"] = [1600, 900]
    assert cdp.reading["ua"] == held["ua"]
    assert k.tick(now=5.0) is True
    assert len(cdp.applied()) == 2


def test_the_keeper_records_what_the_page_said_with_the_persona_in_place():
    cdp = FakeCDP()
    k = keeper.Keeper(cdp, PERSONA, "x")
    k.install()
    assert k.held == cdp.reading
    # An unreadable page is not a match, so the next tick applies again rather
    # than leaving a page nobody has looked at alone.
    k.held = None
    assert k.matches() is False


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


def test_the_heartbeat_says_what_was_applied_and_what_failed():
    beats = []
    cdp = FakeCDP(fail={"Emulation.setLocaleOverride"})
    k = keeper.Keeper(cdp, PERSONA, "x")
    k.heartbeat = beats.append
    k.install()
    # Nothing landed: no apply time, no reading, and the reason is recorded.
    assert beats and beats[-1]["error"]
    assert beats[-1]["applied_at"] is None
    assert beats[-1]["held"] is None
    cdp.fail.clear()
    assert k.tick(now=1.0) is True
    assert beats[-1]["applied_at"]
    assert beats[-1]["error"] is None
    assert beats[-1]["held"]["inner"] == [1600, 813]


def test_a_session_without_a_live_keeper_reports_that(home):
    assert browse.keeper_report("gone", {"keeper_pid": 999999}) == {
        "running": False, "pid": 999999}


def test_a_command_knows_whether_a_keeper_holds_the_session():
    import os

    assert browse._keeper_alive({"keeper_pid": os.getpid()}) is True
    assert browse._keeper_alive({"keeper_pid": 999999}) is False
    assert browse._keeper_alive({}) is False


def _beat(home, name, payload):
    path = browse.sessions_dir() / name / "keeper.status"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


def test_restart_replaces_a_dead_keeper_and_keeps_the_session(home, monkeypatch):
    browse._write_state("s1", {"pid": os.getpid(), "port": 1, "keeper_pid": 999999})
    started = []

    def fake_start(name):
        started.append(name)
        # A live pid: `state` decides whether a keeper is running by its pid, so
        # a stand-in number would be reported as a session with no keeper.
        _beat(home, name, {"applied_at": "2026-01-01T00:00:00Z",
                           "held": {"inner": [1600, 900]}, "error": None,
                           "pid": os.getpid()})
        return os.getpid()

    monkeypatch.setattr(browse, "_start_keeper", fake_start)
    result = browse.restart_keeper("s1", timeout=1.0)
    assert started == ["s1"]
    assert result["ok"] is True
    assert result["pid"] == os.getpid()
    assert result["replaced_pid"] is None
    assert result["keeper"]["held"]["inner"] == [1600, 900]
    # The browser's own pid is untouched: only the keeper was replaced.
    kept = browse.load_state("s1")
    assert kept["pid"] == os.getpid()
    assert kept["keeper_pid"] == os.getpid()


def test_restart_stops_the_keeper_it_replaces(home, monkeypatch):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        browse._write_state("s2", {"pid": os.getpid(), "port": 1, "keeper_pid": other.pid})

        def fake_start(name):
            _beat(home, name, {"applied_at": "2026-01-01T00:00:00Z",
                               "held": {"inner": [1600, 900]}, "error": None, "pid": 4243})
            return 4243

        monkeypatch.setattr(browse, "_start_keeper", fake_start)
        result = browse.restart_keeper("s2", timeout=5.0)
        assert result["replaced_pid"] == other.pid
        assert result["pid"] == 4243
        assert other.wait(timeout=5) is not None, "the replaced keeper has to be gone"
    finally:
        if other.poll() is None:
            other.kill()


def test_open_waits_for_the_first_reading_but_not_forever(home):
    state = {"pid": os.getpid(), "port": 1, "keeper_pid": os.getpid()}
    browse._write_state("slow", state)
    started = time.time()
    report = browse._await_reading("slow", state, timeout=0.2)
    assert time.time() - started < 1.5, "an absent reading must not hang the wait"
    assert report.get("running") is True and report.get("held") is None

    _beat(home, "slow", {"applied_at": "2026-01-01T00:00:00Z",
                          "held": {"inner": [1600, 900]}, "error": None})
    assert browse._await_reading("slow", state, timeout=1.0)["held"] == {"inner": [1600, 900]}


def test_supervise_restarts_a_dead_keeper(home, monkeypatch):
    browse._write_state("s1", {"pid": os.getpid(), "port": 1, "keeper_pid": 999999})
    calls = []

    def fake(name, timeout=5.0):
        calls.append(name)
        browse._write_state(name, dict(browse.load_state(name), keeper_pid=os.getpid()))
        _beat(home, name, {"applied_at": "2026-01-01T00:00:00Z",
                           "held": {"inner": [1600, 900]}, "error": None})
        return {"ok": True, "session": name, "pid": os.getpid(), "keeper": {"held": {}}}

    monkeypatch.setattr(browse, "restart_keeper", fake)
    result = browse.supervise(["s1"], interval=0.05, duration=0.5)
    assert calls == ["s1"], calls
    assert result["events"][0]["action"] == "restart: no keeper running"
    assert result["ok"] is True and result["unhealthy"] == []


def test_supervise_replaces_a_wedged_keeper_after_the_grace(home, monkeypatch):
    browse._write_state("s2", {"pid": os.getpid(), "port": 1, "keeper_pid": os.getpid()})
    _beat(home, "s2", {"applied_at": None, "held": None,
                       "error": "Another locale override is already in effect"})
    calls = []

    def fake(name, timeout=5.0):
        calls.append(time.monotonic())
        _beat(home, name, {"applied_at": "2026-01-01T00:00:00Z",
                           "held": {"inner": [1600, 900]}, "error": None})
        return {"ok": True, "session": name, "pid": os.getpid(), "keeper": {"held": {}}}

    monkeypatch.setattr(browse, "restart_keeper", fake)
    started = time.monotonic()
    result = browse.supervise(["s2"], interval=0.05, duration=1.0, grace=0.3)
    assert len(calls) == 1, calls
    assert calls[0] - started >= 0.25, "a wedged keeper gets its grace before replacement"
    assert result["events"][0]["action"].startswith("restart: Another locale")


def test_supervise_never_touches_a_healthy_session(home, monkeypatch):
    browse._write_state("s3", {"pid": os.getpid(), "port": 1, "keeper_pid": os.getpid()})
    _beat(home, "s3", {"applied_at": "2026-01-01T00:00:00Z",
                       "held": {"inner": [1600, 900]}, "error": None})
    monkeypatch.setattr(browse, "restart_keeper",
                        lambda *a, **k: pytest.fail("a clean session must be left alone"))
    result = browse.supervise(["s3"], interval=0.05, duration=0.3)
    assert result["events"] == [] and result["ok"] is True


def test_supervise_reopens_a_browser_that_died(home, monkeypatch):
    browse._write_state("dead", {"pid": 999999, "port": 1, "headless": True,
                                 "last_url": "https://example.com/inbox",
                                 "persona": "safari-mac-0000",
                                 "persona_values": {"ua": "Mozilla/5.0 (Macintosh) Safari",
                                                    "tz": "America/Denver"}})
    calls = []

    def fake_reopen(name, prior, timeout=30.0, previous=None):
        calls.append((name, prior.get("last_url"), (previous or {}).get("ended_with")))
        browse._write_state(name, dict(prior, pid=os.getpid(), keeper_pid=os.getpid()))
        _beat(home, name, {"applied_at": "2026-01-01T00:00:00Z",
                           "held": {"inner": [1600, 900]}, "error": None})
        return {"ok": True, "session": name, "pid": os.getpid()}

    monkeypatch.setattr(browse, "reopen_session", fake_reopen)
    result = browse.supervise(["dead"], interval=0.05, duration=0.4)
    assert calls == [("dead", "https://example.com/inbox", "no close")]
    assert result["events"][0]["action"] == "reopen: browser was gone"
    assert result["events"][0]["ok"] is True
    assert result["events"][0]["previous"]["writes_at_risk"] is True
    assert result["previous"]["dead"]["ended_with"] == "no close"
    assert result["ok"] is True and result["unhealthy"] == []


def test_supervise_says_why_a_proxied_session_cannot_reopen(home):
    """Proxy credentials are never in the record, so the reopen is refused, not faked."""
    browse._write_state("px", {"pid": 999999, "port": 1, "headless": True,
                               "last_url": "https://example.com",
                               "persona_values": {"ua": "Mozilla/5.0 Safari",
                                                  "proxy": {"server": "socks5://127.0.0.1:1080",
                                                            "authRequired": True}}})
    result = browse.supervise(["px"], interval=0.05, duration=0.4)
    event = result["events"][0]
    assert event["action"] == "reopen: browser was gone" and event["ok"] is False
    assert "credentials" in event["error"]
    assert result["ok"] is False and result["unhealthy"] == ["px"]


def test_supervise_stops_watching_a_browser_that_is_gone(home):
    started = time.time()
    result = browse.supervise(["ghost"], interval=0.05, duration=3.0)
    assert result["events"][0]["action"] == "gone"
    assert result["gone"] == ["ghost"]
    assert time.time() - started < 2.0, "there is nothing to wait for once the browser is gone"


def test_a_keeper_that_never_reports_fails_the_restart(home, monkeypatch):
    browse._write_state("s3", {"pid": os.getpid(), "port": 1, "keeper_pid": 0})
    monkeypatch.setattr(browse, "_start_keeper", lambda name: 4244)
    result = browse.restart_keeper("s3", timeout=0.2)
    assert result["ok"] is False
    assert "no reading" in result["keeper"]["error"]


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
        # The keeper reads the session file to find its page, so `open` has to
        # have written it before the keeper starts: a keeper that won that race
        # read nothing, exited, and left the page on the stock browser while
        # `open` reported success.
        assert browse._keeper_alive(browse.load_state("hold")), \
            "the keeper has to be running by the time open returns"

        # And `state` can show it without opening the log: the heartbeat names
        # when the persona landed and the reading it holds.
        deadline = time.time() + 5
        report = browse.keeper_report("hold", browse.load_state("hold"))
        while time.time() < deadline and not report.get("held"):
            time.sleep(0.2)
            report = browse.keeper_report("hold", browse.load_state("hold"))
        assert report["running"] is True, report
        assert report["applied_at"], report
        assert report["error"] is None, report
        assert report["held"]["inner"][0] > 0, report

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
