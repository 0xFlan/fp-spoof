"""The persona patch must not leave descriptor-shape tells in a real browser.

A spoof is only as good as the object graph it leaves behind. These tests read
the shape back: the wrapped methods must look like native data properties, the
patched accessors must stay on the prototype, and no patched function may carry
an extra own key.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from launcher.launch import chrome_path

REPO = Path(__file__).resolve().parents[1]


def test_no_patched_function_is_marked_with_an_own_property():
    """A native method's own keys must stay length,name: no marker property."""
    source = (REPO / "extension" / "src" / "patch.js").read_text(encoding="utf-8")
    assert "var ORIGINAL = '__fpsOriginal__';" not in source
    assert "defineProperty(replacement, ORIGINAL" not in source


def test_wrapped_methods_are_installed_non_enumerably():
    """A native method on a prototype is a non-enumerable data property."""
    source = (REPO / "extension" / "src" / "patch.js").read_text(encoding="utf-8")
    assert "enumerable: true" not in source


@pytest.mark.skipif(chrome_path() is None, reason="no Chromium-family browser installed")
def test_a_live_browser_reports_a_native_shaped_descriptor_graph():
    result = subprocess.run(
        [sys.executable, "tools/stealth_probe.py", "--json"],
        cwd=str(REPO), capture_output=True, text=True, timeout=420,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    rows = json.loads(result.stdout)
    assert rows, "the probe reported no checks"
    failed = [row for row in rows if not row["ok"]]
    assert failed == [], failed
