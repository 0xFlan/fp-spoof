"""The cross-context probe must stay green in a real browser.

The tool launches Chrome through the normal CDP launcher, mounts the unpacked
extension so worker requests receive the same DNR headers, and compares the top
frame, same-origin and cross-origin frames, ``about:blank``, ``srcdoc``, a
dedicated worker, and a shared worker.  It is intentionally a subprocess test:
the point is to observe a real browser, not to mock its globals.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import random

from fpr.fingerprint import gen
from launcher import cross_context
from launcher.launch import chrome_path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "launcher" / "cross_context.py"

LIVE = pytest.mark.skipif(
    chrome_path() is None or not (ROOT / "extension" / "manifest.json").exists(),
    reason="needs Chrome and the unpacked extension",
)

PERSONA = {
    "timezone": "UTC",
    "platform": "windows",
    "languagesZ": ["en-US", "en"],
    "maxTouchPoints": 0,
    "plugins": ["PDF Viewer", "Chrome PDF Viewer"],
    "userAgentData": {"brands": []},
}


def test_the_plugin_family_is_compared_where_a_page_can_read_it():
    expected = cross_context.expected_values(PERSONA)
    page = {
        "label": "top",
        "pluginCount": 2,
        "pluginNames": "PDF Viewer,Chrome PDF Viewer",
        "pdfViewerEnabled": True,
        "headers": {},
    }
    rows = {row["field"]: row for row in cross_context._context_rows("top", page, expected)}
    assert rows["pluginCount"]["ok"] and rows["pluginNames"]["ok"]
    assert rows["pdfViewerEnabled"]["ok"]


def test_a_page_that_reports_the_wrong_plugin_family_fails_the_row():
    expected = cross_context.expected_values(PERSONA)
    page = {
        "label": "top",
        "pluginCount": 0,
        "pluginNames": "",
        "pdfViewerEnabled": False,
        "headers": {},
    }
    rows = {row["field"]: row for row in cross_context._context_rows("top", page, expected)}
    assert not rows["pluginCount"]["ok"]
    assert not rows["pluginNames"]["ok"]
    assert not rows["pdfViewerEnabled"]["ok"]


def test_a_worker_without_a_plugin_array_is_not_reported_as_a_mismatch():
    expected = cross_context.expected_values(PERSONA)
    worker = {
        "label": "worker",
        "pluginCount": None,
        "pluginNames": None,
        "pdfViewerEnabled": None,
        "headers": {},
    }
    fields = {row["field"] for row in cross_context._context_rows("worker", worker, expected)}
    assert "pluginCount" not in fields
    assert "pdfViewerEnabled" not in fields


def test_a_safari_persona_expects_no_client_hints():
    """Safari has no userAgentData and no Sec-CH-UA, so absence is the target."""
    persona = gen(random.Random(7), "safari", "mac")
    expected = cross_context.expected_values(persona)
    assert expected["uadBrands"] == [] and expected["headerBrands"] == []
    assert expected["uadPlatform"] is None and expected["headerPlatform"] is None
    assert expected["uadMobile"] is None and expected["headerMobile"] is None

    clean = {"label": "top", "uadBrands": "", "headers": {}}
    rows = {row["field"]: row for row in cross_context._context_rows("top", clean, expected)}
    assert rows["uadBrands"]["ok"]
    assert rows["header:sec-ch-ua"]["ok"]
    assert rows["header:sec-ch-ua-platform"]["ok"]

    leaked = {
        "label": "top",
        "uadBrands": "Chromium/131,Google Chrome/131",
        "headers": {"sec-ch-ua": '"Chromium";v="131"', "sec-ch-ua-platform": '"macOS"'},
    }
    leaked_rows = {row["field"]: row for row in cross_context._context_rows("top", leaked, expected)}
    assert not leaked_rows["uadBrands"]["ok"]
    assert not leaked_rows["header:sec-ch-ua"]["ok"]


@LIVE
def test_cross_context_identity_has_no_mismatches():
    result = subprocess.run(
        [sys.executable, "-m", "launcher.cross_context"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=300,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "RESULT: PASS" in result.stdout, output
    assert "0 mismatches" in result.stdout, output
    assert "worker" in result.stdout and "shared" in result.stdout, output
    assert "header:sec-ch-ua-platform" in result.stdout, output
    assert "pluginCount" in result.stdout, output
