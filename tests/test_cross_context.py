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

from launcher.launch import chrome_path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "launcher" / "cross_context.py"

pytestmark = pytest.mark.skipif(
    chrome_path() is None or not (ROOT / "extension" / "manifest.json").exists(),
    reason="needs Chrome and the unpacked extension",
)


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
