"""`browse swap` and `browse wipe` against a real browser.

Swapping is the whole purchase story in one verb: different device, empty jar,
same page.  These tests start Chrome because the parts that matter -- the
profile directory, the applied persona, the cookies -- only exist once one is
running.
"""

import random

import pytest

from launcher import browse
from launcher.launch import chrome_path
from models import store
from fpr.fingerprint import gen

pytestmark = pytest.mark.skipif(chrome_path() is None,
                                reason="no Chromium-family browser is installed")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    store.init_db()
    return tmp_path / "home"


def _add(name, platform="mac"):
    persona = gen(random.Random(abs(hash(name)) % 10_000), "chrome", platform)
    persona["name"] = name
    store.upsert(name, browser="chrome", platform=platform, persona=persona)
    return persona


def _cookie(cdp):
    cdp.call("Network.setCookie", {"name": "shopper", "value": "seen",
                                   "domain": ".example.test", "path": "/"})


def test_swap_purges_the_jar_and_replaces_the_device(home):
    first = _add("swap-one")
    second = _add("swap-two")
    browse.open_session("cart", first, headless=True, url="about:blank")
    try:
        cdp, _ = browse._connect("cart")
        try:
            _cookie(cdp)
            assert cdp.call("Network.getAllCookies", {}).get("cookies"), "cookie must be set first"
        finally:
            cdp.close()

        result = browse.swap("cart")

        assert result["ok"] is True
        assert result["purged"] is True
        assert result["to"] in ("swap-one", "swap-two")
        chosen = first if result["to"] == "swap-one" else second
        cdp, state = browse._connect("cart")
        try:
            assert cdp.evaluate("navigator.userAgent") == chosen["ua"]
            assert not cdp.call("Network.getAllCookies", {}).get("cookies"), "jar has to be empty"
        finally:
            cdp.close()
        assert state["persona"] == result["to"]
        # The old profile was thrown away; a fresh one was created by the new browser.
        profile = browse.sessions_dir() / "cart" / "profile"
        assert profile.is_dir()
    finally:
        browse.close_session("cart", purge=True)


def test_swap_to_a_named_persona(home):
    first = _add("from-here")
    _add("to-there")
    browse.open_session("pick", first, headless=True, url="about:blank")
    try:
        result = browse.swap("pick", persona="to-there")
        assert result["to"] == "to-there"
        assert result["from"] == "from-here"
        row = store.get("to-there")
        assert row is not None
        assert browse.evaluate("pick", "navigator.userAgent")["value"] == row["persona"]["ua"]
    finally:
        browse.close_session("pick", purge=True)


def test_a_persona_held_by_another_session_is_a_warning(home):
    one = _add("held-a")
    _add("held-b")
    browse.open_session("left", one, headless=True, url="about:blank")
    browse.open_session("right", one, headless=True, url="about:blank")
    try:
        result = browse.swap("right", persona="held-a")
        assert result["ok"] is True
        assert "also open in left" in result["warning"]
    finally:
        browse.close_session("left", purge=True)
        browse.close_session("right", purge=True)


def test_swap_moves_the_route_with_the_device(home):
    from fpr import proxypool

    url_a = "http://10.9.0.1:8001"
    url_b = "http://10.9.0.2:8002"
    proxypool._write_lines([url_a, url_b])
    for url in (url_a, url_b):
        proxypool._record(url, {"ok": True, "ip": "203.0.113.7", "country": "US",
                                "city": "Dallas", "checked": 1_700_000_000.0})
    first = _add("route-a")
    first["proxy"] = {"scheme": "http", "host": "10.9.0.1", "port": 8001}
    first["proxyUrl"] = url_a
    first["proxyMeta"] = {"ip": "203.0.113.7"}
    store.upsert("route-a", browser="chrome", platform="mac", persona=first)
    _add("route-b")
    browse.open_session("moving", first, headless=True, url="about:blank")
    try:
        result = browse.swap("moving")
        assert result["to"] == "route-b"
        assert result["route"] == url_b
        assert store.get("route-b")["persona"]["proxyUrl"] == url_b
        # The persona left behind frees the route, so it has one holder.
        assert not store.get("route-a")["persona"].get("proxy")
        assert proxypool.entries()[0]["claimed_by"] is None
        assert proxypool.entries()[1]["claimed_by"] == "route-b"
    finally:
        browse.close_session("moving", purge=True)


def test_swap_can_keep_the_exit_on_purpose(home):
    from fpr import proxypool

    url_a = "http://10.9.0.1:8001"
    proxypool._write_lines([url_a])
    proxypool._record(url_a, {"ok": True, "ip": "203.0.113.7", "country": "US",
                              "city": "Dallas", "checked": 1_700_000_000.0})
    first = _add("pin-a")
    first["proxy"] = {"scheme": "http", "host": "10.9.0.1", "port": 8001}
    first["proxyUrl"] = url_a
    store.upsert("pin-a", browser="chrome", platform="mac", persona=first)
    _add("pin-b")
    browse.open_session("pinned", first, headless=True, url="about:blank")
    try:
        result = browse.swap("pinned", keep_route=True)
        assert result["route"] == url_a
        assert store.get("pin-b")["persona"]["proxyUrl"] == url_a
        assert not store.get("pin-a")["persona"].get("proxyUrl")
    finally:
        browse.close_session("pinned", purge=True)


def test_swap_warns_when_the_pool_is_spent(home):
    from fpr import proxypool

    url_a = "http://10.9.0.1:8001"
    proxypool._write_lines([url_a])
    proxypool._record(url_a, {"ok": True, "ip": "203.0.113.7", "country": "US",
                              "city": "Dallas", "checked": 1_700_000_000.0})
    first = _add("only-a")
    first["proxy"] = {"scheme": "http", "host": "10.9.0.1", "port": 8001}
    first["proxyUrl"] = url_a
    store.upsert("only-a", browser="chrome", platform="mac", persona=first)
    _add("only-b")
    browse.open_session("spent", first, headless=True, url="about:blank")
    try:
        result = browse.swap("spent")
        assert result["ok"] is True
        assert "no free route" in result["route_warning"]
    finally:
        browse.close_session("spent", purge=True)


def test_swap_refuses_a_session_that_is_not_running(home):
    with pytest.raises(browse.BrowseError, match="no browsing session|not running"):
        browse.swap("ghost")


def test_wipe_drops_storage_for_the_named_origin(home):
    persona = _add("wiper")
    browse.open_session("wipe", persona, headless=True, url="about:blank")
    try:
        cdp, _ = browse._connect("wipe")
        try:
            _cookie(cdp)
        finally:
            cdp.close()
        result = browse.wipe("wipe", origins=["https://example.test"])
        assert result["ok"] is True
        assert result["cookies_dropped"] >= 1
        cdp, _ = browse._connect("wipe")
        try:
            assert not cdp.call("Network.getAllCookies", {}).get("cookies")
        finally:
            cdp.close()
    finally:
        browse.close_session("wipe", purge=True)
