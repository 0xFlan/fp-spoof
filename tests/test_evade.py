"""`browse evade`: a refused exit is swapped for another, the device kept."""

import argparse

import pytest

from fpr import net
from launcher import browse
from models import store

OLD = "http://10.9.0.1:8001"
NEW = "http://10.9.0.2:8002"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FPSPOOF_DB", raising=False)
    store.init_db()
    yield tmp_path / "home"
    store.close()


class FakeCDP:
    def __init__(self, view):
        self.view = view
        self.closed = False
        self.listener = None

    def close(self):
        self.closed = True


def _persona(name="shopper"):
    persona = {"name": name, "ua": "persona-ua", "geo": {"country": "US"},
               "proxy": net.parse(OLD), "proxyUrl": OLD}
    store.upsert(name, browser="chrome", platform="mac", persona=persona)
    return persona


def _wired(monkeypatch, views, entry=NEW, cooled=(), taken="entry"):
    calls = {"closed": 0, "opened": [], "cooled": []}
    monkeypatch.setattr(browse, "load_state", lambda name: {
        "session": name, "persona": "shopper", "last_url": "https://shop.example/cart",
        "headless": True})
    iterator = iter(views)

    def connect(name):
        return FakeCDP(None), {}

    monkeypatch.setattr(browse, "_connect", connect)
    monkeypatch.setattr(browse, "_view", lambda cdp: next(iterator, views[-1]))
    monkeypatch.setattr(browse, "close_session",
                        lambda name, purge=False, timeout=5.0: calls.__setitem__("closed", calls["closed"] + 1) or {"ok": True})
    monkeypatch.setattr(browse, "open_session",
                        lambda name, persona, **kw: calls["opened"].append(kw) or {"ok": True, "headless": kw.get("headless")})

    from fpr import proxypool
    monkeypatch.setattr(proxypool, "cool",
                        lambda host, url: calls["cooled"].append((host, url)))
    monkeypatch.setattr(proxypool, "cooled", lambda host: list(cooled))

    def take(persona, avoid=(), rng=None):
        calls["avoid"] = set(avoid)
        if taken is None:
            return None
        persona["proxy"] = net.parse(entry)
        persona["proxyUrl"] = entry
        return {"url": entry, "proxy": net.parse(entry), "display": NEW, "meta": {}}

    monkeypatch.setattr(proxypool, "take", take)
    return calls


def test_evade_moves_the_route_keeps_the_device_and_cools_the_old_exit(home, monkeypatch):
    _persona()
    blocked = {"status": 403, "title": "Forbidden", "text": "Access denied", "url": "https://shop.example/cart"}
    clear = {"status": 200, "title": "Cart", "text": "your cart", "url": "https://shop.example/cart"}
    calls = _wired(monkeypatch, [blocked, clear])

    result = browse.evade("cart")

    assert result["ok"] is True and result["evaded"] is True
    assert result["host"] == "shop.example"
    assert result["from"] == OLD and result["route"] == NEW
    assert calls["cooled"] == [("shop.example", OLD)]
    assert OLD in calls["avoid"]
    assert calls["closed"] == 1 and calls["opened"][0]["proxy"] == NEW
    assert calls["opened"][0]["url"] == "https://shop.example/cart"


def test_evade_without_another_route_leaves_the_session_alone(home, monkeypatch):
    _persona()
    blocked = {"status": 429, "title": "Slow down", "text": "rate limited", "url": "https://shop.example/cart"}
    calls = _wired(monkeypatch, [blocked], taken=None)

    result = browse.evade("cart")

    assert result["ok"] is False and "no other free route" in result["error"]
    assert calls["closed"] == 0


def test_a_challenge_needs_force(home, monkeypatch):
    _persona()
    wall = {"status": 503, "title": "Just a moment", "text": "checking your browser", "url": "https://shop.example/"}
    _wired(monkeypatch, [wall])

    with pytest.raises(browse.BrowseError) as caught:
        browse.evade("cart")
    assert "solve" in str(caught.value)


def test_a_blocked_exit_that_still_blocks_cools_the_new_route_too(home, monkeypatch):
    _persona()
    wall = {"status": 403, "title": "Forbidden", "text": "nope", "url": "https://shop.example/"}
    calls = _wired(monkeypatch, [wall, wall])

    result = browse.evade("cart")

    assert result["ok"] is False and result["blocked"]["kind"] == "denied"
    assert calls["cooled"] == [("shop.example", OLD), ("shop.example", NEW)]


def test_go_evade_retries_the_navigation_once(monkeypatch):
    seen = {}

    def navigate(name, url, timeout=30.0):
        return {"ok": False, "blocked": {"kind": "denied"}, "url": url}

    def evade(name, timeout=30.0):
        seen["evaded"] = True
        return {"ok": True, "evaded": True}

    monkeypatch.setattr(browse, "navigate", navigate)
    monkeypatch.setattr(browse, "evade", evade)
    args = argparse.Namespace(browse_command="go", session="cart",
                              url="https://shop.example/", timeout=5.0, evade=True)

    result = browse.run(args)

    assert seen.get("evaded") is True
    assert result["attempts"] == 2
    assert result["first"]["kind"] == "denied"


def test_a_failed_reopen_puts_the_old_route_back_on_the_profile(home, monkeypatch):
    _persona()
    blocked = {"status": 403, "title": "Forbidden", "text": "nope", "url": "https://shop.example/"}
    calls = _wired(monkeypatch, [blocked])

    def open_session(name, persona, **kw):
        calls["opened"].append(kw)
        if kw.get("proxy") == NEW:
            raise browse.BrowseError("chrome did not come up")
        return {"ok": True}

    monkeypatch.setattr(browse, "open_session", open_session)

    with pytest.raises(browse.BrowseError):
        browse.evade("cart")

    row = store.get("shopper")
    assert row["persona"]["proxyUrl"] == OLD
    assert [kw["proxy"] for kw in calls["opened"]] == [NEW, OLD]
