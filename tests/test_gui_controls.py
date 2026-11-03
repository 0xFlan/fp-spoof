"""The GUI controls must change the page, not just the DOM.

The heavy lifting is in ``tools/gui_controls_roundtrip.py``: it opens the real
extension pages in Chrome, saves through the worker, observes the page through
``PROBE_JS``, and restarts the same profile to prove persistence. This wrapper
keeps that run in the normal suite and skips only when the environment cannot
mount the extension.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from launcher.launch import chrome_path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "gui_controls_roundtrip.py"

pytestmark = pytest.mark.skipif(
    chrome_path() is None or not (ROOT / "extension" / "manifest.json").exists(),
    reason="needs Chrome and the unpacked extension",
)


def test_persona_controls_reach_the_page_and_survive_restart():
    result = subprocess.run(
        [sys.executable, str(TOOL)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=420,
    )
    output = result.stdout + result.stderr
    if result.returncode == 0 and "SKIP:" in result.stdout:
        pytest.skip(output.strip())
    assert result.returncode == 0, output
    assert "RESULT: PASS" in result.stdout, output
