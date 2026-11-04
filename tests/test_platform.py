"""Platform guarantees: reported version, database durability, process safety."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from fpr.version import version
from models import store

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def temp_home(tmp_path, monkeypatch):
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FPSPOOF_DB", raising=False)
    yield tmp_path
    store.close()


def test_reported_version_matches_every_source():
    reported = version()
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    manifest = json.loads(
        (REPO / "extension" / "manifest.json").read_text(encoding="utf-8")
    )
    assert 'version = "%s"' % reported in pyproject
    assert manifest["version"] == reported
    assert reported in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")


def test_cli_reports_the_version():
    result = subprocess.run(
        [sys.executable, "-m", "api.cli", "--version"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "fps %s" % version()


def test_connection_reports_its_durability_settings(temp_home):
    store.upsert(name="settings", browser="chrome", platform="windows", persona={})
    info = store.connection_info()
    assert info["path"] == str(store.db_path())
    assert info["journal_mode"] == "wal"
    assert info["synchronous"] == 1
    assert info["busy_timeout_ms"] == store.BUSY_TIMEOUT_MS


def test_two_processes_write_one_database_without_loss(temp_home):
    env = dict(os.environ, FPSPOOF_HOME=str(temp_home / "home"))
    script = (
        "import sys\n"
        "from models import store\n"
        "prefix = sys.argv[1]\n"
        "for slot in range(20):\n"
        "    store.upsert(name='%s-%d' % (prefix, slot), browser='chrome',\n"
        "                 platform='windows', persona={'slot': slot})\n"
    )
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script, prefix],
            cwd=str(REPO),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for prefix in ("left", "right")
    ]
    for process in processes:
        _, stderr = process.communicate(timeout=120)
        assert process.returncode == 0, stderr

    database = sqlite3.connect(str(store.db_path()))
    try:
        rows = database.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
    finally:
        database.close()
    assert rows == 40
