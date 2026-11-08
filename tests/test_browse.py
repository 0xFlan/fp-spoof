"""The agent-browsing surface: frame codec, block classification, sessions.

These tests do not start a browser.  They cover the parts that decide what an
agent is told -- the transport frames, the vendor classification, and the
session records -- because those are the parts that fail silently.
"""

import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time

import pytest

from launcher import browse, ws
from launcher.launch import apply_persona_overrides, chrome_path


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

@pytest.mark.parametrize("payload", [b"", b"hello", b"x" * 125, b"y" * 126,
                                     b"z" * 70000])
def test_frames_round_trip_at_every_length_class(payload):
    frame = ws.encode_frame(payload)
    parsed, used = ws.decode_frame(frame)
    assert parsed["payload"] == payload
    assert parsed["opcode"] == 0x1
    assert used == len(frame)


def test_client_frames_are_masked():
    """Chrome closes the socket on an unmasked client frame."""
    frame = ws.encode_frame(b"hello")
    assert frame[1] & 0x80, "the mask bit has to be set"
    parsed, _ = ws.decode_frame(frame)
    assert parsed["payload"] == b"hello"


def test_incomplete_frame_asks_for_more_bytes():
    frame = ws.encode_frame(b"y" * 300)
    for cut in (1, 2, 5, len(frame) - 1):
        with pytest.raises(ws.WebSocketError):
            ws.decode_frame(frame[:cut])


# --------------------------------------------------------------------------
# what counts as a block
# --------------------------------------------------------------------------

def _view(**overrides):
    view = {"url": "https://example.test/", "title": "", "text": "", "frames": [], "status": 200}
    view.update(overrides)
    return view


def test_cloudflare_challenge_is_named():
    blocked = browse.classify_block(_view(title="Just a moment...",
                                          text="Checking your browser before accessing"))
    assert blocked["vendor"] == "cloudflare"
    assert blocked["kind"] == "challenge"
    assert "wait --until free" in blocked["action"]


def test_datadome_interstitial_is_named_from_its_frame():
    blocked = browse.classify_block(_view(
        title="example.test",
        text="Please enable JS and disable any ad blocker",
        frames=["https://geo.captcha-delivery.com/captcha/?initialCid=abc"],
    ))
    assert blocked["vendor"] == "datadome"
    assert blocked["kind"] == "challenge"


def test_akamai_reference_page_is_a_refusal_not_a_challenge():
    blocked = browse.classify_block(_view(
        title="Access Denied",
        text="You don't have permission to access this server. Reference #18.abc",
        status=403,
    ))
    assert blocked["vendor"] == "akamai"
    assert blocked["kind"] == "denied"


def test_rate_limit_is_reported_as_rate_limit():
    blocked = browse.classify_block(_view(status=429, text="Too many requests"))
    assert blocked["kind"] == "rate-limited"
    assert "request rate" in blocked["action"]


def test_a_captcha_widget_on_a_real_page_is_not_a_wall():
    """A login form with Turnstile on it is a form, not a block."""
    blocked = browse.classify_block(_view(
        title="Sign in - example",
        text=("Sign in to continue. " + "Account help and documentation. " * 40),
        frames=["https://challenges.cloudflare.com/turnstile/v0/api.js"],
    ))
    assert blocked is None


def test_a_plain_page_is_not_blocked():
    assert browse.classify_block(_view(title="Example", text="Hello there", status=200)) is None


# --------------------------------------------------------------------------
# session records
# --------------------------------------------------------------------------

@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def test_session_state_round_trips(home):
    state = {"pid": os.getpid(), "port": 9222, "persona": "chrome-windows-0000"}
    browse._write_state("work", state)
    loaded = browse.load_state("work")
    assert loaded["port"] == 9222
    assert browse.list_sessions()[0]["session"] == "work"


def test_a_dead_session_is_pruned_instead_of_reported(home):
    browse._write_state("gone", {"pid": 999999, "port": 9222})
    assert browse.list_sessions() == []
    assert not (browse.sessions_dir() / "gone.json").exists()


def test_session_names_cannot_escape_the_sessions_directory(home):
    for name in ("../escape", "a/b", "", "x" * 41):
        with pytest.raises(browse.BrowseError):
            browse.load_state(name)


def test_state_flags_a_profile_whose_endings_keep_costing_writes(home, capsys):
    """A keeper is not the only way a session can be unhealthy; the profile's record says so."""
    from api import cli

    browse._write_state("habit", {"pid": os.getpid(), "port": 9222})
    browse._write_state("steady", {"pid": os.getpid(), "port": 9223})
    browse._record_ending("habit", {"signalled": "sigterm"}, 1)
    browse._record_ending("habit", {"signalled": "sigkill"}, 2)
    browse._record_ending("steady", {"signalled": "sigterm"}, 3)
    assert cli.main(["browse", "state"]) == 0, \
        "a profile record is not a keeper failure, so the exit status stays 0"
    shown = json.loads(capsys.readouterr().out)
    assert shown["costing_writes"] == ["habit"]
    by_name = {entry["session"]: entry for entry in shown["sessions"]}
    assert by_name["habit"]["recent"]["ended"] == ["sigterm", "sigkill"]
    assert by_name["steady"]["recent"]["cost_writes"] == 1, "one lost write is not a pattern"


def test_state_exits_non_zero_and_names_a_failing_keeper(home, capsys):
    """A keeper alive but unable to apply means the pages are not the persona."""
    from api import cli

    browse._write_state("warm", {"pid": os.getpid(), "port": 9222,
                                 "keeper_pid": os.getpid()})
    heartbeat = browse.sessions_dir() / "warm" / "keeper.status"
    heartbeat.parent.mkdir(parents=True, exist_ok=True)
    heartbeat.write_text(json.dumps({"applied_at": None, "held": None,
                                     "error": "Another locale override is already in effect"}))
    assert cli.main(["browse", "state"]) == 1
    shown = json.loads(capsys.readouterr().out)
    assert shown["wedged"] == ["warm"]
    assert shown["sessions"][0]["keeper"]["error"]

    heartbeat.write_text(json.dumps({"applied_at": "2026-01-01T00:00:00Z",
                                     "held": {"inner": [1600, 900]}, "error": None}))
    assert cli.main(["browse", "state"]) == 0
    assert json.loads(capsys.readouterr().out)["wedged"] == []


def _write_beat(name, payload):
    path = browse.sessions_dir() / name / "keeper.status"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


def test_watch_returns_as_soon_as_the_keeper_holds_a_reading(home, capsys):
    from api import cli

    browse._write_state("ready", {"pid": os.getpid(), "port": 9222, "keeper_pid": os.getpid()})
    _write_beat("ready", {"applied_at": "2026-01-01T00:00:00Z",
                          "held": {"inner": [1600, 900]}, "error": None})
    started = time.time()
    assert cli.main(["browse", "watch", "--session", "ready", "--timeout", "5"]) == 0
    assert time.time() - started < 2, "a clean session must not sit out the timeout"
    assert json.loads(capsys.readouterr().out)["keeper"]["held"]["inner"] == [1600, 900]


def test_watch_gives_up_and_repeats_the_keepers_error(home, capsys):
    from api import cli

    browse._write_state("stuck", {"pid": os.getpid(), "port": 9222, "keeper_pid": os.getpid()})
    _write_beat("stuck", {"applied_at": None, "held": None,
                          "error": "Another locale override is already in effect"})
    assert cli.main(["browse", "watch", "--session", "stuck", "--timeout", "0.3"]) == 1
    shown = json.loads(capsys.readouterr().out)
    assert shown["ok"] is False
    assert "locale override" in shown["error"]


def test_watch_with_no_keeper_says_restart_without_waiting(home, capsys):
    from api import cli

    browse._write_state("orphan", {"pid": os.getpid(), "port": 9222, "keeper_pid": 999999})
    started = time.time()
    assert cli.main(["browse", "watch", "--session", "orphan", "--timeout", "10"]) == 1
    assert time.time() - started < 2, "a keeper that is gone will not come back by waiting"
    assert "restart" in json.loads(capsys.readouterr().out)["error"]


def test_closing_an_unknown_session_is_an_error_not_a_crash(home):
    with pytest.raises(browse.BrowseError):
        browse.close_session("never-started")


# --------------------------------------------------------------------------
# the script we inject
# --------------------------------------------------------------------------

def test_snapshot_script_is_valid_javascript(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path / "snapshot.js"
    path.write_text("const view = %s;\n" % browse.SNAPSHOT_JS)
    result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_snapshot_script_reports_the_signals_a_block_check_needs():
    for marker in ("elements", "frames", "responseStatus", "readyState", "innerText"):
        assert marker in browse.SNAPSHOT_JS


def test_the_agent_path_never_enables_the_console():
    """One command fewer for a page to see; evaluate works without the console."""
    source = open("launcher/browse.py").read() + open("launcher/ws.py").read()
    assert '"Runtime.enable"' not in source


# --------------------------------------------------------------------------
# the persona script has to actually run
# --------------------------------------------------------------------------

def test_the_persona_script_waits_for_the_page_domain():
    """Adding a script answers with an identifier even when it installs nothing.

    A live session on bot.sannysoft.com read `typeof window.__FPS_PERSONA__` as
    `undefined` while every command reported success, because
    `Page.addScriptToEvaluateOnNewDocument` only takes effect after
    `Page.enable`.  The order is the whole guarantee, so it is asserted here.
    """
    calls = []
    apply_persona_overrides(lambda method, params=None: calls.append(method),
                            {"ua": "Mozilla/5.0"}, "window.__FPS_PERSONA__ = {};")
    assert "Page.enable" in calls
    assert calls.index("Page.enable") < calls.index("Page.addScriptToEvaluateOnNewDocument")


@pytest.mark.skipif(chrome_path() is None, reason="no Chromium-family browser is installed")
def test_a_browsing_session_runs_the_persona_patch(home):
    """The JavaScript layer, not just the CDP overrides, reaches the document."""
    from fpr.fingerprint import gen

    persona = gen(random.Random(7), "chrome", "mac")
    persona["name"] = "browse-live"
    browse.open_session("live", persona, headless=True,
                        url="data:text/html,<title>probe</title><h1>probe</h1>")
    try:
        found = browse.evaluate(
            "live",
            "JSON.stringify({prelude: typeof window.__FPS_PERSONA__, "
            "availH: screen.availHeight, ua: navigator.userAgent})",
        )
        data = json.loads(found["value"])
    finally:
        browse.close_session("live", purge=True)
    assert data["prelude"] == "object"
    assert data["availH"] == persona["availY"]
    assert data["ua"] == persona["ua"]


# --------------------------------------------------------------------------
# the verbs an agent needs to act on a page
# --------------------------------------------------------------------------

def test_find_matches_label_value_href_and_role():
    elements = [
        {"ref": "e1", "tag": "a", "name": "Sign in", "href": "https://example.test/login",
         "selector": "a"},
        {"ref": "e2", "tag": "input", "name": "Search", "value": "", "selector": "input"},
        {"ref": "e3", "tag": "button", "name": "Continue", "selector": "button"},
    ]
    assert [m["ref"] for m in browse.match_elements(elements, "sign")] == ["e1"]
    assert [m["ref"] for m in browse.match_elements(elements, "LOGIN")] == ["e1"]
    assert [m["ref"] for m in browse.match_elements(elements, "search")] == ["e2"]
    assert browse.match_elements(elements, "nothing here") == []
    assert browse.match_elements(elements, "") == []
    assert len(browse.match_elements(elements, "s", limit=1)) == 1


def test_select_script_is_valid_javascript(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    path = tmp_path / "select.js"
    path.write_text("const chosen = %s;\n" % (browse.SELECT_JS % ('"select"', '"x"')))
    result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


# --------------------------------------------------------------------------
# ending a session
# --------------------------------------------------------------------------

def _child(code="import time; time.sleep(30)"):
    """A process standing in for a browser, so these tests start none."""
    import sys
    return subprocess.Popen([sys.executable, "-c", code])


def test_close_asks_the_browser_to_close_so_the_profile_keeps_its_writes(home, monkeypatch):
    """A close request is what writes the profile; a signal is not a substitute."""
    proc = _child()
    calls = []

    class FakeCDP:
        def call(self, method, params=None, timeout=None):
            calls.append(method)
            if method == "Browser.close":
                proc.terminate()
            return {}

        def close(self):
            pass

    monkeypatch.setattr(browse, "_pid_alive", lambda pid: proc.poll() is None)
    monkeypatch.setattr(browse.SocketCDP, "connect",
                        staticmethod(lambda url, timeout=5: FakeCDP()))
    browse._write_state("bye", {"pid": proc.pid, "port": 1, "cdp": "ws://127.0.0.1:1/x"})
    try:
        result = browse.close_session("bye")
    finally:
        proc.wait(timeout=5)
    assert calls == ["Browser.close"]
    assert result["ok"] is True and result["closed"] is True
    assert result["how"] == {"exited": True, "asked": True, "signalled": None}
    assert not browse._state_path("bye").exists()


def test_a_stop_that_is_not_honoured_escalates_to_sigkill(home, monkeypatch):
    proc = _child("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)")
    monkeypatch.setattr(browse, "_pid_alive", lambda pid: proc.poll() is None)
    try:
        how = browse._stop_browser(proc.pid, timeout=0.4)
    finally:
        proc.wait(timeout=5)
    assert how == {"exited": True, "asked": False, "signalled": "sigkill"}


def test_close_keeps_the_record_when_the_browser_will_not_die(home, monkeypatch):
    monkeypatch.setattr(browse, "_stop_browser",
                        lambda *args, **kwargs: {"exited": False, "asked": True,
                                                 "signalled": "sigkill"})
    browse._write_state("stuck", {"pid": os.getpid(), "port": 1, "cdp": "ws://x"})
    result = browse.close_session("stuck")
    assert result["ok"] is False and result["closed"] is False
    assert str(os.getpid()) in result["error"]
    assert browse._state_path("stuck").exists(), "the record is the only way back to it"
    browse._state_path("stuck").unlink()


@pytest.mark.skipif(chrome_path() is None, reason="no Chromium-family browser is installed")
def test_open_ends_a_browser_it_could_not_configure_through_the_same_close(home, monkeypatch):
    import signal
    from fpr.fingerprint import gen

    persona = gen(random.Random(11), "chrome", "mac")
    persona["name"] = "wonky"
    stopped = []

    def fake_stop(pid, cdp_url=None, port=None, timeout=5.0):
        stopped.append((pid, port))
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        return {"exited": True, "asked": False, "signalled": "sigkill"}

    def broken(port, timeout):
        raise browse.BrowseError("devtools never answered")

    monkeypatch.setattr(browse, "_stop_browser", fake_stop)
    monkeypatch.setattr(browse, "_wait_for_devtools", broken)
    with pytest.raises(browse.BrowseError) as caught:
        browse.open_session("wonky", persona, headless=True, timeout=3)
    assert "could not configure the browser" in str(caught.value)
    assert len(stopped) == 1 and stopped[0][0] > 0 and stopped[0][1] > 0


def test_close_takes_a_timeout_and_records_how_it_ended(home, monkeypatch):
    seen = {}

    def fake_stop(pid, cdp_url=None, port=None, timeout=5.0):
        seen["timeout"] = timeout
        return {"exited": True, "asked": True, "signalled": "sigterm"}

    monkeypatch.setattr(browse, "_stop_browser", fake_stop)
    browse._write_state("slow", {"pid": os.getpid(), "port": 1, "cdp": "ws://x"})
    result = browse.close_session("slow", timeout=0.4)
    assert seen["timeout"] == 0.4
    assert result["ok"] is True and result["how"]["signalled"] == "sigterm"
    endings = json.loads((browse.sessions_dir() / "slow" / "endings.json").read_text())["endings"]
    assert endings[-1]["ended_with"] == "sigterm" and endings[-1]["pid"] == os.getpid()
    previous = browse._previous_exit("slow")
    assert previous["ended_with"] == "sigterm"
    assert previous["recent"]["ended"] == ["sigterm"]
    assert previous["recent"]["cost_writes"] == 1
    shutil.rmtree(browse.sessions_dir() / "slow", ignore_errors=True)


def test_close_refuses_a_timeout_that_cannot_wait(home):
    browse._write_state("zero", {"pid": os.getpid(), "port": 1, "cdp": "ws://x"})
    with pytest.raises(browse.BrowseError):
        browse.close_session("zero", timeout=0)
    assert browse._state_path("zero").exists(), "a refused close touches nothing"
    browse._state_path("zero").unlink()


def test_previous_exit_names_a_browser_nothing_closed(home):
    proc = _child()
    proc.kill()
    proc.wait(timeout=5)
    browse._write_state("crashed", {"pid": proc.pid, "port": 1, "cdp": "ws://x",
                                    "started": "then"})
    previous = browse._previous_exit("crashed")
    assert previous["ended_with"] == "no close" and previous["writes_at_risk"] is True
    browse._state_path("crashed").unlink()


def test_previous_exit_is_silent_about_a_clean_close(home):
    assert browse._previous_exit("fresh") is None
    browse.sessions_dir().mkdir(parents=True, exist_ok=True)
    browse._record_ending("clean", {"exited": True, "asked": True, "signalled": None}, 1)
    assert browse._endings("clean")[-1]["ended_with"] == "clean"
    assert browse._previous_exit("clean") is None


def test_state_does_not_erase_a_death_it_prunes(home, capsys):
    """The listing is a read of the record, so it must not be what loses it."""
    from api import cli

    proc = _child()
    proc.kill()
    proc.wait(timeout=5)
    browse._write_state("gone", {"pid": proc.pid, "port": 1, "cdp": "ws://x",
                                 "started": "then"})
    assert cli.main(["browse", "state"]) == 0
    assert json.loads(capsys.readouterr().out)["sessions"] == []
    assert browse._endings("gone")[-1]["ended_with"] == "no close"
    assert browse._previous_exit("gone")["recent"]["cost_writes"] == 1


def test_endings_verb_shows_the_record_it_kept(home, capsys):
    from api import cli

    browse.sessions_dir().mkdir(parents=True, exist_ok=True)
    browse._record_ending("habit", {"signalled": None}, 4, "no close")
    browse._record_ending("habit", {"signalled": "sigterm"}, 5)
    assert cli.main(["browse", "endings", "--session", "habit"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert [entry["ended_with"] for entry in shown["endings"]] == ["no close", "sigterm"]
    assert shown["recent"]["cost_writes"] == 2
    assert shown["window"] == browse.ENDING_WINDOW


def test_endings_verb_reads_the_record_without_consuming_it(home, capsys):
    """A dead browser it reports as unreported must still warn the next open."""
    from api import cli

    proc = _child()
    proc.kill()
    proc.wait(timeout=5)
    browse._write_state("dead", {"pid": proc.pid, "port": 1, "cdp": "ws://x",
                                 "started": "then"})
    assert cli.main(["browse", "endings", "--session", "dead"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["endings"] == [] and shown["unreported"]["pid"] == proc.pid
    assert browse._previous_exit("dead")["ended_with"] == "no close"


def test_endings_keep_only_the_last_few(home):
    for kind in ("sigterm", "clean", "sigkill", "clean", "sigkill", "clean"):
        browse._record_ending("many", {"signalled": None if kind == "clean" else kind}, 7)
    assert [entry["ended_with"] for entry in browse._endings("many")] == [
        "clean", "sigkill", "clean", "sigkill", "clean"]
    assert browse._previous_exit("many") is None, "a clean last ending says nothing"


def test_repeated_deaths_read_as_a_pattern(home):
    """Each death is one ending, so a session killed again and again is visible as such."""
    previous = None
    for _ in range(3):
        proc = _child()
        proc.kill()
        proc.wait(timeout=5)
        browse._write_state("habit", {"pid": proc.pid, "port": 1, "cdp": "ws://x",
                                      "started": "then"})
        previous = browse._previous_exit("habit")
        browse._state_path("habit").unlink()
    assert previous["recent"] == {"endings": 3, "cost_writes": 3,
                                  "ended": ["no close", "no close", "no close"]}


@pytest.mark.skipif(chrome_path() is None, reason="no Chromium-family browser is installed")
def test_open_reports_a_previous_end_that_cost_writes(home, monkeypatch):
    from fpr.fingerprint import gen

    persona = gen(random.Random(12), "chrome", "mac")
    persona["name"] = "afterkill"
    told = {"ended_with": "no close", "writes_at_risk": True, "note": "gone"}
    monkeypatch.setattr(browse, "_previous_exit", lambda name: dict(told))
    result = browse.open_session("afterkill", persona, headless=True)
    try:
        assert result["previous"] == told
    finally:
        browse.close_session("afterkill", purge=True)
