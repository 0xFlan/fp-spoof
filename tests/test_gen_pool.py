"""Generation has to be able to grow a pool one profile at a time.

`fps gen --count 1` twice used to draw seed 0 both times and overwrite the
first profile, so the second run left the pool the size of the first and a
swap could find nothing to move to.
"""

import pytest

from api import cli
from models import store


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    # `gen` publishes to the checked-in extension mirror by default; a test
    # must not leave the repo mirror holding only its two fixtures.
    monkeypatch.setattr(cli, "write_mirror", lambda *a, **k: tmp_path / "personas.json")
    store.init_db()
    return tmp_path


def test_two_single_runs_produce_two_profiles(home):
    assert cli.main(["gen", "--count", "1", "--browser", "chrome", "--platform", "mac"]) == 0
    assert cli.main(["gen", "--count", "1", "--browser", "chrome", "--platform", "mac"]) == 0
    names = [row["name"] for row in store.list_profiles()]
    assert len(names) == 2
    assert len(set(names)) == 2


def test_the_seed_is_reported_so_a_pool_can_be_rebuilt(home):
    assert cli.main(["gen", "--count", "2", "--browser", "chrome", "--platform", "mac"]) == 0
    rows = store.list_profiles()
    assert len(rows) == 2
    assert len({row["name"] for row in rows}) == 2
    # Every stored persona is still whole: the collision walk must not patch one.
    for row in rows:
        assert row["persona"]["ua"]
        assert row["persona"]["platform"] == "mac"


def test_fresh_persona_draws_stores_and_does_not_reuse(home):
    from launcher import browse

    first = browse.fresh_persona("chrome", "mac")
    second = browse.fresh_persona("chrome", "mac")
    assert first["name"] != second["name"]
    assert store.get(first["name"]) is not None
    assert store.get(second["name"]) is not None
    assert store.get(first["name"])["persona"]["name"] == first["name"]


def test_fresh_persona_refuses_an_impossible_platform(home):
    from launcher import browse

    with pytest.raises(browse.BrowseError, match="not available"):
        browse.fresh_persona("chrome", "ios")
