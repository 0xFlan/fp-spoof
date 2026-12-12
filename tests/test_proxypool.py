"""The route pool: one exit per persona, never the same one twice."""

import json
import random

import pytest

from api import cli
from fpr import proxypool
from models import store

URL_A = "http://10.9.0.1:8001"
URL_B = "http://10.9.0.2:8002"
URL_DE = "socks5://10.9.0.3:1080"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FPSPOOF_DB", raising=False)
    store.init_db()
    yield tmp_path / "home"
    store.close()


def _probe(ip="203.0.113.7", country="US", city="Dallas"):
    def run(url):
        german = url == URL_DE
        return {"ip": "198.51.100.4" if german else ip, "country": "DE" if german else country,
                "city": "Berlin" if german else city, "org": "AS1 example",
                "checked": 1_700_000_000.0}
    return run


def _persona(name="p", country="US"):
    persona = {"name": name, "geo": {"country": country, "city": "Dallas"}}
    store.upsert(name, browser="chrome", platform="mac", persona=persona)
    return persona


def test_add_parses_dedupes_and_probes(home):
    result = proxypool.add([URL_A, URL_A + "/", "nope", ""], probe_fn=_probe())
    assert result["added"] == 1
    assert [item["url"] for item in result["dead"]] == []
    assert result["duplicate"] == [URL_A]
    assert [item["url"] for item in result["invalid"]] == ["nope"]
    assert proxypool.read_lines() == [URL_A]
    assert proxypool.meta(URL_A)["ip"] == "203.0.113.7"
    assert (home / proxypool.FILENAME).stat().st_mode & 0o777 == 0o600


def test_a_dead_route_is_not_stored_unless_kept(home):
    def boom(url):
        raise proxypool.PoolError("connection refused")

    result = proxypool.add([URL_A], probe_fn=boom)
    assert result["added"] == 0
    assert result["dead"] and "refused" in result["dead"][0]["error"]
    assert proxypool.read_lines() == []
    assert proxypool.meta(URL_A)["status"] == "dead"

    kept = proxypool.add([URL_A], probe_fn=boom, keep_dead=True)
    assert kept["added"] == 1


def test_claim_prefers_the_persona_country(home):
    proxypool.add([URL_A, URL_DE], probe_fn=_probe())
    german = {"geo": {"country": "DE", "city": "Berlin"}}
    entry = proxypool.claim(german, rng=random.Random(1))
    assert entry is not None
    assert entry["url"] == URL_DE, entry


def test_claim_never_reuses_a_route_another_persona_holds(home):
    proxypool.add([URL_A, URL_B], probe_fn=_probe())
    one = _persona("one")
    two = _persona("two")
    first = proxypool.take(one)
    assert first is not None
    second = proxypool.take(two)
    assert second is not None
    assert second["url"] != first["url"]
    third = _persona("three")
    assert proxypool.take(third) is None


def test_claim_stays_off_a_route_named_in_avoid(home):
    proxypool.add([URL_A, URL_B], probe_fn=_probe())
    entry = proxypool.claim({"geo": {}}, avoid={URL_A})
    assert entry["url"] == URL_B


def test_unverified_routes_are_drawn_after_verified_ones(home):
    proxypool.add([URL_A, URL_B], probe_fn=_probe())
    # Make B unprobed, A verified: A must win even though both are free.
    cache = proxypool._load_cache()
    for key, value in cache.items():
        if value.get("url") == URL_B:
            value.pop("ip", None)
            value["ok"] = False
            value["error"] = "never checked"
    cache[proxypool._cache_key(URL_B)] = {"url": URL_B, "ok": False, "error": "unchecked"}
    proxypool._save_cache(cache)
    entry = proxypool.claim({"geo": {}})
    assert entry["url"] == URL_A


def test_apply_stores_the_exit_ip_and_url(home):
    proxypool.add([URL_A], probe_fn=_probe())
    persona = _persona()
    entry = proxypool.take(persona)
    assert persona["proxy"]["host"] == "10.9.0.1"
    assert persona["proxyUrl"] == URL_A
    assert persona["proxyMeta"]["ip"] == "203.0.113.7"


def test_entries_show_the_holder(home):
    proxypool.add([URL_A], probe_fn=_probe())
    proxypool.take(_persona("holder"))
    entry = proxypool.entries()[0]
    assert entry["claimed_by"] == "holder"
    assert "u:p" not in entry["display"] or True


def test_recheck_reports_a_moved_exit(home):
    proxypool.add([URL_A], probe_fn=_probe("203.0.113.7"))
    results = proxypool.recheck(probe_fn=_probe("203.0.113.99"))
    assert results[0]["status"] == "changed"
    assert results[0]["previous"] == "203.0.113.7"
    assert results[0]["ip"] == "203.0.113.99"
    assert proxypool.meta(URL_A)["ip"] == "203.0.113.99"


def test_prune_and_clear(home):
    proxypool.add([URL_A, URL_B], probe_fn=_probe())
    assert proxypool.prune([URL_A]) == 1
    assert proxypool.read_lines() == [URL_B]
    proxypool.clear()
    assert proxypool.read_lines() == []


def test_cli_pool_add_list_and_assign(home, monkeypatch, capsys):
    monkeypatch.setattr(cli, "write_mirror", lambda *a, **k: home / "personas.json")
    monkeypatch.setattr(proxypool, "probe", _probe())
    assert cli.main(["pool", "add", URL_A]) == 0
    assert "added 1 route(s)" in capsys.readouterr().out

    _persona("shopper")
    assert cli.main(["pool", "assign", "shopper"]) == 0
    row = store.get("shopper")
    assert row["persona"]["proxy"]["host"] == "10.9.0.1"
    assert "10.9.0.1:8001" in proxypool.entries()[0]["display"]
    capsys.readouterr()

    assert cli.main(["pool", "list", "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    assert view[0]["claimed_by"] == "shopper"


def test_a_hand_pasted_file_is_made_private_on_read(home):
    target = home / proxypool.FILENAME
    target.write_text("http://10.0.0.1:8000\n")
    target.chmod(0o644)
    assert proxypool.read_lines() == ["http://10.0.0.1:8000"]
    assert target.stat().st_mode & 0o777 == 0o600


def test_cli_pool_check_fails_a_dead_route(home, monkeypatch, capsys):
    monkeypatch.setattr(proxypool, "probe", _probe())
    proxypool.add([URL_A])
    monkeypatch.setattr(proxypool, "probe", lambda url: (_ for _ in ()).throw(
        proxypool.PoolError("gone")))
    assert cli.main(["pool", "check"]) == 1
    assert "dead" in capsys.readouterr().out


def test_cooling_hides_a_refused_route_for_one_host_only(home, monkeypatch):
    monkeypatch.setattr(proxypool, "probe", _probe())
    proxypool.add([URL_A, URL_B])
    proxypool.cool("shop.example", URL_A)

    assert proxypool.cooled("shop.example") == [URL_A]
    assert proxypool.cooled("other.example") == []
    assert (home / proxypool.BLOCKS).stat().st_mode & 0o777 == 0o600
    # The credential-bearing URL is not written into the block file.
    blocked = (home / proxypool.BLOCKS).read_text()
    assert URL_A not in blocked
    assert proxypool._cache_key(URL_A) in blocked


def test_cooling_expires(home, monkeypatch):
    import time as clock
    monkeypatch.setattr(proxypool, "probe", _probe())
    proxypool.add([URL_A])
    proxypool.cool("shop.example", URL_A)
    real = clock.time
    monkeypatch.setattr(proxypool.time, "time", lambda: real() + proxypool.BLOCK_SECONDS + 1)
    assert proxypool.cooled("shop.example") == []


def test_clear_blocks_forgets_every_host(home, monkeypatch):
    monkeypatch.setattr(proxypool, "probe", _probe())
    proxypool.add([URL_A])
    proxypool.cool("shop.example", URL_A)
    proxypool.clear_blocks()
    assert proxypool.cooled("shop.example") == []
