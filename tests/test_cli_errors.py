"""Bad CLI input must return a message and an exit code, never a traceback."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from api import cli as cli_module

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path):
    home = tmp_path / "home"
    extension = tmp_path / "extension"
    (extension / "src").mkdir(parents=True)
    return dict(
        os.environ,
        FPSPOOF_HOME=str(home),
        FPSPOOF_DB=str(tmp_path / "cli.db"),
        FPSPOOF_EXTENSION=str(extension),
        FPSPOOF_WORKSPACE=str(home / "workspace.json"),
    )


def _run(args, env):
    return subprocess.run(
        [sys.executable, "-m", "api.cli"] + args,
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _assert_clean_failure(result, code=2):
    assert result.returncode == code, result.stderr
    assert "Traceback" not in result.stderr
    assert "error:" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["roll", "-b", "safari", "-p", "windows", "--seed", "1", "--no-sync"],
        ["launch", "--browser", "safari", "--platform", "windows",
         "--chrome", "/bin/true", "--dry-run", "--no-extension"],
        ["verify", "--browser", "safari", "--platform", "windows",
         "--chrome", "/bin/true"],
        ["launch", "--browser", "bogus", "--chrome", "/bin/true",
         "--dry-run", "--no-extension"],
        ["verify", "--browser", "bogus", "--chrome", "/bin/true"],
    ],
)
def test_impossible_browser_platform_pairs_are_clean_errors(args, env):
    _assert_clean_failure(_run(args, env))


@pytest.mark.parametrize("count", ["0", "-1"])
def test_gen_requires_a_positive_count(count, env):
    _assert_clean_failure(_run(["gen", "-n", count, "--no-sync", "--json"], env))


@pytest.mark.parametrize("widen", [["--count", "2"], ["--all"]])
def test_gen_refuses_a_name_it_cannot_apply(widen, env):
    """A --name that would be dropped for most rows must fail, not be ignored."""
    result = _run(["gen", "--name", "only-one", "--no-sync", "--json"] + widen, env)
    _assert_clean_failure(result)
    assert "--name needs exactly one profile" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["geo", "--lat", "91", "--lon", "0"],
        ["geo", "--lat", "-91", "--lon", "0"],
        ["geo", "--lat", "0", "--lon", "181"],
        ["geo", "--lat", "nan", "--lon", "0"],
        ["geo", "--lat", "inf", "--lon", "0"],
    ],
)
def test_geo_rejects_non_finite_and_out_of_range_coordinates(args, env):
    _assert_clean_failure(_run(args, env))


def test_export_refuses_an_unwritable_destination(env):
    assert _run(["gen", "-n", "1", "--no-sync"], env).returncode == 0
    blocked = Path(env["FPSPOOF_HOME"]).parent / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")

    exported = _run(["export", "--out", str(blocked / "bundle.json")], env)
    assert exported.returncode == 1
    assert "cannot write export" in exported.stderr
    assert "Traceback" not in exported.stderr

    workspace = _run(["workspace", "export", "--out", str(blocked / "workspace.json")], env)
    assert workspace.returncode == 1
    assert "cannot write workspace" in workspace.stderr
    assert "Traceback" not in workspace.stderr


def test_launch_dry_run_rejects_a_missing_binary(env):
    result = _run(
        ["launch", "--dry-run", "--chrome", "/no/such/browser", "--no-extension"],
        env,
    )
    assert result.returncode == 1
    assert "browser binary not found" in result.stderr
    assert "Traceback" not in result.stderr


def test_launch_wraps_a_failed_process_start(env, tmp_path):
    binary = tmp_path / "not-executable"
    binary.write_text("not a browser\n", encoding="utf-8")
    result = _run(["launch", "--chrome", str(binary), "--no-extension"], env)
    assert result.returncode == 1
    assert "could not start browser" in result.stderr
    assert "Traceback" not in result.stderr


def test_verify_rejects_a_malformed_extension_mirror(env):
    mirror = Path(env["FPSPOOF_EXTENSION"]) / "personas.json"
    mirror.write_text("[]", encoding="utf-8")
    result = _run(["verify", "--extension", "--chrome", "/bin/true"], env)
    assert result.returncode == 1
    assert "no valid personas object" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("extension", [False, True])
def test_verify_json_is_machine_readable(extension, tmp_path, monkeypatch, capsys):
    mirror = tmp_path / "personas.json"
    mirror.write_text(json.dumps({
        "default": "sample",
        "personas": {"sample": {"ua": "Mozilla/5.0"}},
    }), encoding="utf-8")
    monkeypatch.setattr(cli_module, "extension_dir", lambda: tmp_path)

    def fake_verify(persona, **kwargs):
        return {"persona": persona, "checks": [{"name": "sample", "ok": True}],
                "passed": True}

    monkeypatch.setattr("launcher.launch.verify_persona", fake_verify)
    args = argparse.Namespace(
        browser="chrome", platform="windows", chrome="/fake/Chrome", seed=1,
        headful=False, name=None, extension=extension, tls=False,
        tls_fingerprint=None, json=True,
    )
    assert cli_module.cmd_verify(args) == 0
    output = capsys.readouterr().out
    parsed = json.loads(output)
    assert parsed["passed"] is True
    assert "checks passed" not in output


def test_verify_banner_names_the_persona_it_loaded(tmp_path, monkeypatch, capsys):
    mirror = tmp_path / "personas.json"
    mirror.write_text(json.dumps({
        "default": "sample",
        "personas": {"sample": {"ua": "Mozilla/5.0",
                                "browser": "safari", "platform": "ios"}},
    }), encoding="utf-8")
    monkeypatch.setattr(cli_module, "extension_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "launcher.launch.verify_persona",
        lambda persona, **kwargs: {"checks": [{
            "name": "sample", "ok": True, "expected": "a", "actual": "a",
        }]},
    )
    args = argparse.Namespace(
        browser="chrome", platform="windows", chrome="/fake/Chrome", seed=1,
        headful=False, name=None, extension=True, tls=False,
        tls_fingerprint=None, json=False,
    )
    assert cli_module.cmd_verify(args) == 0
    output = capsys.readouterr().out
    assert "verifying safari on ios" in output
    assert "verifying chrome on windows" not in output


def test_relay_rejects_impossible_ports_without_a_traceback(env):
    assert _run(["roll", "-b", "chrome", "-p", "windows", "--seed", "2",
                 "--name", "relaytest", "--no-sync"], env).returncode == 0
    assert _run(["proxy", "relaytest", "--url",
                 "socks5://alice:secret@127.0.0.1:1080"], env).returncode == 0
    for port in ("-1", "70000"):
        result = _run(["relay", "relaytest", "--port", port], env)
        _assert_clean_failure(result)
