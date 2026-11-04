"""The GUI controls must change the page, not just the DOM.

The heavy lifting is in ``tools/gui_controls_roundtrip.py``: it opens the real
extension pages in Chrome, saves through the worker, observes the page through
``PROBE_JS``, and restarts the same profile to prove persistence. This wrapper
keeps that run in the normal suite and skips only when the environment cannot
mount the extension.
"""

from __future__ import annotations

import os
import shutil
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


SCHEMA = ROOT / "extension" / "src" / "schema.js"

SCHEMA_PROBE = """
const { TUNE_BUNDLES, NOISE_BUNDLE, tuneChoices, tuneValue, tunePatch } =
  await import(process.env.SCHEMA_URL);
const base = {
  platform: 'mac', screenX: 1600, screenY: 900, pixelRatio: 2,
  hardwareConcurrency: 8, deviceMemory: 8,
  webglRenderer: 'ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)',
  webglVendor: 'Google Inc. (Apple)', canvasSeed: 11, audioSeed: 22
};
const alt = { ...base, screenX: 1920, screenY: 1080, pixelRatio: 1,
  webglRenderer: 'ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)' };
const foreign = { ...base, platform: 'windows', screenX: 3840, screenY: 2160 };
const keys = TUNE_BUNDLES.map((bundle) => bundle.key).join(',');
if (keys !== 'screen,hardware,gpu') throw new Error('bundles: ' + keys);
const choices = tuneChoices(TUNE_BUNDLES[0], { a: base, b: alt, c: foreign }, base);
if (choices.length !== 2) throw new Error('platform filter: ' + choices.length);
const other = choices.find((choice) => choice.value !== tuneValue(TUNE_BUNDLES[0], base));
const patch = tunePatch(TUNE_BUNDLES[0], other.value);
if (patch.screenX !== 1920 || patch.screenY !== 1080 || patch.pixelRatio !== 1) {
  throw new Error('screen patch: ' + JSON.stringify(patch));
}
if (tunePatch(TUNE_BUNDLES[0], 'nonsense') !== null) throw new Error('bad value accepted');
if (tunePatch(TUNE_BUNDLES[1], '[8]') !== null) throw new Error('short tuple accepted');
const gpu = tunePatch(TUNE_BUNDLES[2], tuneValue(TUNE_BUNDLES[2], alt));
if (gpu.webglRenderer !== alt.webglRenderer || gpu.webglVendor !== alt.webglVendor) {
  throw new Error('gpu patch');
}
if (NOISE_BUNDLE.key !== 'noise' || NOISE_BUNDLE.fields.length !== 2) {
  throw new Error('noise bundle');
}
console.log('BUNDLES_OK');
"""


def test_popup_builds_its_tune_rows_from_the_schema():
    html = (ROOT / "extension" / "src" / "popup.html").read_text(encoding="utf-8")
    popup = (ROOT / "extension" / "src" / "popup.js").read_text(encoding="utf-8")
    assert 'id="tune-bundles"' in html
    assert "tune-screen" not in html and "tune-hardware" not in html
    assert "TUNE_BUNDLES" in popup and "NOISE_BUNDLE" in popup


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_tune_bundles_are_one_declaration():
    result = subprocess.run(
        ["node", "--input-type=module", "-e", SCHEMA_PROBE],
        cwd=str(ROOT),
        env=dict(os.environ, SCHEMA_URL=SCHEMA.as_uri()),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "BUNDLES_OK" in result.stdout
