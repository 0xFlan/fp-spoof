"""Wheel/sdist packaging and installed-asset regressions."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from fpr import assets

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "data/browsers.json",
    "data/geo.json",
    "extension/manifest.json",
    "extension/personas.json",
    "extension/geo.json",
    "extension/icons/icon16.png",
    "extension/icons/icon32.png",
    "extension/icons/icon48.png",
    "extension/icons/icon128.png",
    "extension/src/background.js",
    "extension/src/network.js",
    "extension/src/options.css",
    "extension/src/options.html",
    "extension/src/options.js",
    "extension/src/patch.js",
    "extension/src/persona.js",
    "extension/src/popup.css",
    "extension/src/popup.html",
    "extension/src/popup.js",
    "extension/src/schema.js",
    "extension/src/workspace.js",
)


@pytest.fixture(scope="module")
def distributions(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    result = subprocess.run(
        [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(out), str(ROOT)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    wheel = next(out.glob("fp_spoof-*.whl"))
    sdist = next(out.glob("fp_spoof-*.tar.gz"))
    return wheel, sdist


def _source_bytes(relative: str) -> bytes:
    return (ROOT / relative).read_bytes()


def test_wheel_contains_the_complete_runtime_asset_set(distributions):
    wheel, _ = distributions
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for relative in REQUIRED:
            matches = [name for name in names if name.endswith("share/fp-spoof/" + relative)]
            assert matches, "%s is missing from %s" % (relative, wheel.name)
            assert archive.read(matches[0]) == _source_bytes(relative), relative
        assert "api/cli.py" in names
        assert "fpr/assets.py" in names
        assert not any(name.endswith("DIST_ARTIFACTS.md") for name in names)
        assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)


def test_sdist_contains_the_complete_runtime_asset_set(distributions):
    _, sdist = distributions
    with tarfile.open(sdist, "r:gz") as archive:
        members = {member.name: member for member in archive.getmembers() if member.isfile()}
        for relative in REQUIRED:
            matches = [name for name in members if name.endswith("/" + relative)]
            assert matches, "%s is missing from %s" % (relative, sdist.name)
            extracted = archive.extractfile(members[matches[0]])
            assert extracted is not None
            assert extracted.read() == _source_bytes(relative), relative
        assert any(name.endswith("/fpr/assets.py") for name in members)
        assert any(name.endswith("/MANIFEST.in") for name in members)
        assert any(name.endswith("/docs/ui-council.md") for name in members)
        assert not any(name.endswith("/DIST_ARTIFACTS.md") for name in members)


def test_installed_layout_resolves_data_and_seeds_a_writable_extension(
    tmp_path, monkeypatch
):
    shared = tmp_path / "prefix" / "share" / "fp-spoof"
    shutil.copytree(ROOT / "data", shared / "data")
    shutil.copytree(ROOT / "extension", shared / "extension")

    monkeypatch.setattr(assets, "source_root", lambda: None)
    monkeypatch.setattr(assets, "_shared_root", lambda: shared)
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FPSPOOF_EXTENSION", raising=False)

    assert assets.data_file("browsers.json").read_bytes() == _source_bytes("data/browsers.json")
    assert assets.patch_file().read_bytes() == _source_bytes("extension/src/patch.js")
    extension = assets.extension_dir()
    assert extension == tmp_path / "home" / "extension"
    assert (extension / "manifest.json").read_bytes() == _source_bytes(
        "extension/manifest.json"
    )
    assert (extension / "src" / "patch.js").is_file()

    # A generated mirror belongs to the user and must survive a re-seed.
    generated = extension / "personas.json"
    generated.write_text('{"personas": {"mine": {}}}', encoding="utf-8")
    assert assets.extension_dir() == extension
    assert generated.read_text(encoding="utf-8") == '{"personas": {"mine": {}}}'


def test_extension_override_wins_even_in_a_source_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("FPSPOOF_EXTENSION", str(tmp_path))
    assert assets.extension_dir() == tmp_path
