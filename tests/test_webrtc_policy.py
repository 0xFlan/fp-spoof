from pathlib import Path

from launcher.launch import WEBRTC_UDP_FLAG, webrtc_args

LAUNCHER = Path(__file__).resolve().parent.parent / "launcher"


def test_the_udp_guard_does_not_need_a_proxy():
    # The leak was measured on a persona with no proxy: proxy_args added
    # nothing, so ICE gathered host and srflx candidates with the real address.
    assert webrtc_args({"webrtcPolicy": "filter"}) == [WEBRTC_UDP_FLAG]
    assert webrtc_args({"ua": "x"}) == [WEBRTC_UDP_FLAG]
    assert webrtc_args(None) == [WEBRTC_UDP_FLAG]


def test_the_persona_can_still_turn_the_guard_off():
    assert webrtc_args({"webrtcPolicy": "off"}) == []
    assert webrtc_args({"webrtcPolicy": "OFF"}) == []


def test_both_launchers_wire_the_guard_in():
    for name in ("launch.py", "browse.py"):
        source = (LAUNCHER / name).read_text(encoding="utf-8")
        assert "webrtc_args(" in source, name


def test_the_page_guard_removes_address_bearing_candidates():
    source = (LAUNCHER.parent / "extension" / "src" / "patch.js").read_text(encoding="utf-8")
    # The public srflx candidate is the one a detector wants; filtering only
    # private ranges left it in place.
    assert "ADDRESS" in source
    # A relay candidate carries the relay's address, not this machine's.
    assert " typ relay" in source


def test_browse_pumps_worker_targets():
    source = (LAUNCHER / "browse.py").read_text(encoding="utf-8")
    assert "WorkerTargets(" in source
    assert "workers.pump(" in source
