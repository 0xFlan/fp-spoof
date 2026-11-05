"""The agent-browsing surface: frame codec, block classification, sessions.

These tests do not start a browser.  They cover the parts that decide what an
agent is told -- the transport frames, the vendor classification, and the
session records -- because those are the parts that fail silently.
"""

import json
import os
import shutil
import subprocess

import pytest

from launcher import browse, ws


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
