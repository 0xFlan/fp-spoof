"""Workspace lifecycle, redaction, merge/replace, and CLI wiring."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from fix.redact import has_credentials, redact_persona
from models import store
from models import workspace

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def home(tmp_path, monkeypatch):
    store.close()
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FPSPOOF_WORKSPACE", str(tmp_path / "home" / "workspace.json"))
    monkeypatch.delenv("FPSPOOF_DB", raising=False)
    yield tmp_path
    store.close()


def _persona(name: str, proxy: dict | None = None) -> dict:
    return {
        "name": name,
        "browser": "chrome",
        "platform": "windows",
        "screenX": 1920,
        "screenY": 1080,
        "pixelRatio": 1,
        "hardwareConcurrency": 8,
        "deviceMemory": 8,
        "touchPoints": 0,
        "languagesZ": ["en-US", "en"],
        "timezone": "America/New_York",
        "ua": "Mozilla/5.0 Chrome/131.0.0.0 Safari/537.36",
        "webglRenderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060, D3D11)",
        "proxy": proxy,
    }


def _row(name: str, pool: str = "default", **kwargs) -> None:
    store.upsert(
        name=name,
        pool=pool,
        browser="chrome",
        platform="windows",
        entropy=20.0,
        fpjs=1.0,
        persona=_persona(name, **kwargs),
    )


def test_redaction_removes_credentials_and_marks_auth():
    raw = {
        "proxy": {
            "mode": "fixed_servers",
            "scheme": "http",
            "host": "10.0.0.1",
            "port": 8080,
            "username": "alice",
            "password": "s3cret",
            "bypass": ["localhost"],
        },
        "nested": {"username": "not-a-proxy-credential"},
        "proxyUrl": "socks5://bob:hunter2@10.0.0.2:1080",
        "note": "upstream http://carol:pw@example.test/path",
    }
    clean = redact_persona(raw)
    assert "alice" not in json.dumps(clean)
    assert "s3cret" not in json.dumps(clean)
    assert "bob" not in json.dumps(clean) and "hunter2" not in json.dumps(clean)
    assert "carol" not in json.dumps(clean) and "pw" not in json.dumps(clean)
    assert clean["proxy"]["authRequired"] is True
    assert "username" not in clean["proxy"]
    assert "username" not in clean["nested"]
    assert clean["proxyUrl"] == "socks5://10.0.0.2:1080"
    assert clean["note"] == "upstream http://example.test/path"
    assert redact_persona("socks5://dave:secret@10.0.0.3:1080") == "socks5://10.0.0.3:1080"
    assert redact_persona("socks5://dave@10.0.0.3:1080") == "socks5://10.0.0.3:1080"
    mixed = {"proxy": {"Scheme": "socks5", "Host": "10.0.0.4", "Port": 1080,
                       "Username": "erin", "Password": "topsecret",
                       "Credential": "also-secret"}}
    assert "erin" not in json.dumps(redact_persona(mixed))
    assert "topsecret" not in json.dumps(redact_persona(mixed))
    assert "also-secret" not in json.dumps(redact_persona(mixed))
    assert has_credentials(mixed)
    assert has_credentials(raw)
    assert not has_credentials(clean)


def test_local_state_file_is_owner_only(home):
    path = workspace.write_state({"enabled": True, "active": None, "locks": [], "overrides": {}})
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_workspace_round_trip_merge_and_replace(home):
    _row("generated")
    _row("imported", pool=workspace.IMPORT_POOL)
    workspace.write_state({
        "enabled": False,
        "active": "generated",
        "locks": ["screen", "locale"],
        "overrides": {"generated": {"screenX": 2560, "proxy": {
            "mode": "fixed_servers", "scheme": "http", "host": "10.0.0.1",
            "port": 8080, "username": "alice", "password": "s3cret",
        }}},
    })
    exported = workspace.build_workspace()
    text = json.dumps(exported)
    assert "alice" not in text
    assert "s3cret" not in text
    assert exported["personas"]["generated"]["proxy"] is None
    assert exported["locks"] == ["locale", "screen"]
    assert exported["settings"]["enabled"] is False
    assert exported["imports"]["imported"]["name"] == "imported"
    assert not workspace.validate_workspace(exported)

    # Start from different local state, then merge the exported workspace.
    store.close()
    workspace.write_state({"enabled": True, "active": "imported", "locks": ["browser"],
                           "overrides": {"imported": {"screenX": 1280}}})
    summary = workspace.import_workspace(exported, "merge")
    assert summary["mode"] == "merge"
    assert store.get("generated") is not None
    state = workspace.load_state()
    assert state["enabled"] is False
    assert state["active"] == "generated"
    assert state["locks"] == ["browser", "locale", "screen"]
    assert state["overrides"]["imported"]["screenX"] == 1280
    assert state["overrides"]["generated"]["screenX"] == 2560

    replacement = json.loads(json.dumps(exported))
    replacement["active"] = "imported"
    replacement["locks"] = ["gpu"]
    replacement["overrides"] = {"imported": {"screenX": 1600}}
    replacement["settings"]["enabled"] = True
    workspace.import_workspace(replacement, "replace")
    state = workspace.load_state()
    assert state["enabled"] is True
    assert state["active"] == "imported"
    assert state["locks"] == ["gpu"]
    assert state["overrides"] == {"imported": {"screenX": 1600}}
    assert {row["name"] for row in store.list_profiles(workspace.IMPORT_POOL)} == {"imported"}


def test_damaged_local_state_and_malformed_groups_are_tolerated(home):
    state_file = workspace.state_path()
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"locks": None, "overrides": None}), encoding="utf-8")
    assert workspace.load_state()["locks"] == []
    assert workspace.load_state()["overrides"] == {}
    state_file.write_text(json.dumps({"locks": "screen", "overrides": []}), encoding="utf-8")
    assert workspace.load_state()["locks"] == []
    assert workspace.load_state()["overrides"] == {}

    for payload in [
        {"schema": workspace.SCHEMA, "version": 1, "personas": [{}],
         "imports": {}, "overrides": {}},
        {"schema": workspace.SCHEMA, "version": 1, "personas": {}, "imports": {},
         "overrides": [{}]},
    ]:
        errors = workspace.validate_workspace(payload)
        assert any("must be an object" in error for error in errors), errors


def test_malformed_and_future_workspaces_do_not_damage_state(home):
    _row("generated")
    workspace.write_state({"enabled": True, "active": "generated", "locks": ["screen"],
                           "overrides": {"generated": {"screenX": 1920}}})
    before = workspace.state_path().read_text()

    for payload, fragment in [
        ("{nope", "not valid JSON"),
        ({"schema": workspace.SCHEMA, "version": 999, "personas": {},
          "imports": {}, "overrides": {}}, "newer than supported"),
        ({"schema": "wrong", "version": 1, "personas": {},
          "imports": {}, "overrides": {}}, "schema must be"),
        ({"schema": workspace.SCHEMA, "version": 1, "personas": {},
          "imports": {}, "overrides": {}, "active": "missing"}, "unknown persona"),
    ]:
        with pytest.raises(workspace.WorkspaceError) as exc:
            if isinstance(payload, str):
                workspace.parse_workspace(payload)
            else:
                workspace.import_workspace(payload, "replace")
        assert fragment in str(exc.value)
        assert workspace.state_path().read_text() == before


def test_workspace_cli_export_import(home):
    env = dict(os.environ,
               FPSPOOF_HOME=str(home / "home"),
               FPSPOOF_WORKSPACE=str(home / "home" / "workspace.json"),
               FPSPOOF_EXTENSION=str(home / "extension"))
    generated = subprocess.run(
        [sys.executable, "-m", "api.cli", "gen", "--all", "--json"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert generated.returncode == 0, generated.stderr
    target = home / "workspace.json"
    exported = subprocess.run(
        [sys.executable, "-m", "api.cli", "workspace", "export", "--out", str(target)],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert exported.returncode == 0, exported.stderr
    payload = json.loads(target.read_text())
    assert payload["version"] == 1
    assert len(payload["personas"]) == 15
    assert "username" not in target.read_text()

    # An import changes what the extension should show; remove the mirror so
    # the assertion proves the import rebuilt it rather than leaving it alone.
    mirror = home / "extension" / "personas.json"
    bomb = home / "extension" / "src" / "persona.js"
    assert mirror.exists() and bomb.exists()
    mirror.unlink()
    bomb.unlink()

    imported = subprocess.run(
        [sys.executable, "-m", "api.cli", "workspace", "import", str(target),
         "--mode", "replace"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert imported.returncode == 0, imported.stderr
    assert "replace workspace" in imported.stdout
    assert "extension mirror updated" in imported.stdout
    synced = json.loads(mirror.read_text())
    assert bomb.exists()
    assert synced["default"] == workspace.load_state()["active"]
    assert synced["default"] in synced["personas"]


def test_write_state_tolerates_none_and_mirror_extra_is_redacted(home):
    workspace.write_state({"locks": None, "overrides": None})
    state = workspace.load_state()
    assert state["locks"] == [] and state["overrides"] == {}

    from api.cli import write_mirror

    extension = home / "extension"
    extension.mkdir()
    (extension / "src").mkdir()
    import os
    old_extension = os.environ.get("FPSPOOF_EXTENSION")
    os.environ["FPSPOOF_EXTENSION"] = str(extension)
    try:
        write_mirror({"leaky": {"proxy": {
            "mode": "fixed_servers", "scheme": "http", "host": "10.0.0.1",
            "port": 8080, "username": "alice", "password": "s3cret",
        }}})
        text = (extension / "personas.json").read_text()
        assert "alice" not in text and "s3cret" not in text
        assert "authRequired" in text
    finally:
        if old_extension is None:
            os.environ.pop("FPSPOOF_EXTENSION", None)
        else:
            os.environ["FPSPOOF_EXTENSION"] = old_extension


def test_extension_mirror_and_document_start_persona_exclude_credentials(home):
    extension = home / "extension"
    extension.mkdir()
    (extension / "src").mkdir()
    env = dict(os.environ,
               FPSPOOF_HOME=str(home / "home"),
               FPSPOOF_EXTENSION=str(extension))
    generated = subprocess.run(
        [sys.executable, "-m", "api.cli", "gen", "-n", "1"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert generated.returncode == 0, generated.stderr
    proxied = subprocess.run(
        [sys.executable, "-m", "api.cli", "proxy", "chrome-windows-0000",
         "--url", "http://alice:s3cret@10.0.0.5:8080"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert proxied.returncode == 0, proxied.stderr
    mirror_text = (extension / "personas.json").read_text()
    bomb_text = (extension / "src" / "persona.js").read_text()
    assert "alice" not in mirror_text and "s3cret" not in mirror_text, mirror_text
    assert "alice" not in bomb_text and "s3cret" not in bomb_text, bomb_text
    assert "authRequired" in mirror_text


def test_export_and_show_do_not_emit_proxy_credentials(home):
    _row("credentialed")
    store.upsert(
        name="credentialed", pool="default", browser="chrome", platform="windows",
        persona=_persona("credentialed", proxy={
            "mode": "fixed_servers", "scheme": "http", "host": "10.0.0.1",
            "port": 8080, "username": "alice", "password": "s3cret",
        }),
    )
    env = dict(os.environ, FPSPOOF_HOME=str(home / "home"),
               FPSPOOF_EXTENSION=str(home / "extension"))
    exported = subprocess.run(
        [sys.executable, "-m", "api.cli", "export"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert exported.returncode == 0, exported.stderr
    assert "alice" not in exported.stdout
    assert "s3cret" not in exported.stdout
    shown = subprocess.run(
        [sys.executable, "-m", "api.cli", "show", "credentialed", "--json"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert shown.returncode == 0, shown.stderr
    assert "alice" not in shown.stdout
    assert "s3cret" not in shown.stdout
    listed = subprocess.run(
        [sys.executable, "-m", "api.cli", "list", "--json"],
        cwd=str(REPO), env=env, capture_output=True, text=True,
    )
    assert listed.returncode == 0, listed.stderr
    assert "alice" not in listed.stdout
    assert "s3cret" not in listed.stdout
