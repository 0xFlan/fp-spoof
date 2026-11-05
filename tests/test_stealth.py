"""The persona patch must not leave fingerprint-surface tells in a real browser.

A spoof is only as good as the object graph and the values it leaves behind.
These tests read the shape back: the wrapped methods must look like native data
properties, the patched accessors must stay on the prototype, and no patched
function may carry an extra own key. The probe also scores canvas, audio and
cross-realm traps, and those scores are diffable between runs.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from launcher.launch import chrome_path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tools import stealth_probe  # noqa: E402


def test_no_patched_function_is_marked_with_an_own_property():
    """A native method's own keys must stay length,name: no marker property."""
    source = (REPO / "extension" / "src" / "patch.js").read_text(encoding="utf-8")
    assert "var ORIGINAL = '__fpsOriginal__';" not in source
    assert "defineProperty(replacement, ORIGINAL" not in source


def test_wrapped_methods_are_installed_non_enumerably():
    """A native method on a prototype is a non-enumerable data property."""
    source = (REPO / "extension" / "src" / "patch.js").read_text(encoding="utf-8")
    assert "enumerable: true" not in source


def _row(identifier, ok, group="shape", note=""):
    return {"id": identifier, "group": group, "ok": ok, "note": note,
            "expected": "a", "actual": "a", "kind": "parity"}


def test_summarise_scores_each_group_and_the_whole_run():
    checks = [_row("a", True), _row("b", True), _row("c", False, "canvas")]
    summary = stealth_probe.summarise(checks)
    assert summary["total"] == 3
    assert summary["passed"] == 2
    assert summary["failed"] == 1
    assert summary["score"] == 66.7
    assert summary["groups"]["shape"]["score"] == 100.0
    assert summary["groups"]["canvas"]["failed"] == 1


def test_diff_runs_names_regressions_fixes_and_new_checks():
    before = {"score": 100.0, "checks": [_row("a", True), _row("b", True)]}
    after = {"score": 50.0, "checks": [_row("a", True), _row("b", False), _row("c", True)]}
    change = stealth_probe.diff_runs(before, after)
    assert change["regressions"] == ["b"]
    assert change["fixes"] == []
    assert change["added"] == ["c"]
    assert change["removed"] == []
    assert change["score_delta"] == -50.0


def test_diff_runs_reports_a_repair():
    before = {"score": 50.0, "checks": [_row("canvas.cleared_canvas_transparent", False)]}
    after = {"score": 100.0, "checks": [_row("canvas.cleared_canvas_transparent", True)]}
    change = stealth_probe.diff_runs(before, after)
    assert change["fixes"] == ["canvas.cleared_canvas_transparent"]
    assert change["regressions"] == []


def test_save_writes_a_latest_record_and_a_history_copy(tmp_path):
    report = {"when": "2026-11-05T00:00:00+00:00", "score": 100.0, "checks": [_row("a", True)]}
    paths = stealth_probe.save(report, tmp_path)
    assert Path(paths["latest"]).exists()
    assert Path(paths["run"]).exists()
    saved = json.loads(Path(paths["latest"]).read_text())
    assert saved["checks"][0]["id"] == "a"
    assert stealth_probe._history(tmp_path)[0]["score"] == 100.0


def test_a_trap_the_stock_browser_fails_is_not_blamed_on_the_patch():
    stock = {"canvas": {"stable": False}}
    patched = {"canvas": {"stable": False}}
    row = stealth_probe._trap("canvas.repeat_read_stable", "canvas", "stable", stock, patched)
    assert row["ok"] is True
    assert "not attributable" in row["note"]


@pytest.mark.skipif(chrome_path() is None, reason="no Chromium-family browser installed")
def test_a_live_browser_reports_a_native_shaped_descriptor_graph():
    result = subprocess.run(
        [sys.executable, "tools/stealth_probe.py", "--json"],
        cwd=str(REPO), capture_output=True, text=True, timeout=420,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["checks"], "the probe reported no checks"
    assert report["score"] == 100.0, [row for row in report["checks"] if not row["ok"]]
    assert set(report["groups"]) >= {"shape", "canvas", "audio", "realm"}
