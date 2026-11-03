"""Store-package checks for Chrome, Edge, and Brave."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from tools import build_release
from tools import store_check

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extension"


def test_store_check_accepts_the_unpacked_extension():
    assert store_check.check_path(EXTENSION) == []


def test_store_check_accepts_the_release_zip(tmp_path):
    out = tmp_path / "dist"
    report = build_release.build(out)
    assert store_check.check_path(out / report["zip"]) == []


def test_store_check_rejects_update_url(tmp_path):
    copied = tmp_path / "extension"
    shutil.copytree(EXTENSION, copied, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["update_url"] = "https://example.test/updates.xml"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    findings = store_check.check_path(copied)
    assert any("update_url" in message for _, message in findings)


def test_store_check_rejects_dynamic_code(tmp_path):
    copied = tmp_path / "extension"
    shutil.copytree(EXTENSION, copied, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    patch = copied / "src" / "patch.js"
    patch.write_text(patch.read_text(encoding="utf-8") + "\neval('1');\n", encoding="utf-8")
    findings = store_check.check_path(copied)
    assert any("dynamic code" in message for _, message in findings)


def test_manifest_declares_store_metadata():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["short_name"] == "Facet"
    assert manifest["homepage_url"].startswith("https://github.com/")
    assert manifest["minimum_chrome_version"] == "111"
