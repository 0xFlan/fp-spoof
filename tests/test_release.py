"""Release packaging, checksums, and the secret scanner."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from tools import build_release
from tools import secret_scan


def test_secret_scan_accepts_the_real_artifact(tmp_path):
    report = build_release.build(tmp_path / "dist")
    zip_path = Path(report["zip"])
    assert zip_path.exists()
    assert secret_scan.scan_path(zip_path) == []
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    assert digest == report["sha256"]
    checksum = Path(report["checksum"]).read_text()
    assert digest in checksum


def test_release_zip_matches_the_runtime_tree_byte_for_byte(tmp_path):
    report = build_release.build(tmp_path / "dist")
    expected = {
        str(path.relative_to(build_release.EXTENSION)): path.read_bytes()
        for path in build_release.runtime_files()
    }
    with zipfile.ZipFile(report["zip"]) as archive:
        assert set(archive.namelist()) == set(expected)
        assert {name: archive.read(name) for name in expected} == expected
    assert json.loads((build_release.EXTENSION / "manifest.json").read_text())["version"] == report["version"]
    assert report["version"] in (build_release.ROOT / "README.md").read_text()
    assert report["version"] in (build_release.ROOT / "CHANGELOG.md").read_text()


def test_release_version_requires_a_readme_marker(tmp_path, monkeypatch):
    extension = tmp_path / "extension"
    extension.mkdir()
    (extension / "manifest.json").write_text(
        json.dumps({"version": "9.9.9"}), encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text('version = "9.9.9"\n', encoding="utf-8")
    (tmp_path / "README.md").write_text("no release marker\n", encoding="utf-8")
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    monkeypatch.setattr(build_release, "EXTENSION", extension)
    with pytest.raises(RuntimeError, match="README"):
        build_release.version()


def test_release_zip_contains_only_runtime_assets_and_metadata(tmp_path):
    report = build_release.build(tmp_path / "dist")
    names = set(zipfile.ZipFile(report["zip"]).namelist())
    assert "manifest.json" in names
    assert "personas.json" in names
    assert "src/patch.js" in names
    assert "src/workspace.js" in names
    assert "icons/icon32.png" in names
    # Local VPN inventory contains machine-specific interface names and must
    # never be shipped. `fps vpn --sync` writes it locally for the unpacked UI.
    assert "data/vpn.json" not in names
    assert not any(name.startswith("tests/") for name in names)
    assert not any(name.endswith(".pyc") or "__pycache__" in name for name in names)
    assert not any(name.endswith(".map") for name in names)
    assert not any(name.startswith(".") for name in names)
    meta = json.loads((Path(report["zip"]).parent / "release.json").read_text())
    assert meta["version"] == report["version"]
    assert meta["bytes"] == Path(report["zip"]).stat().st_size


def test_secret_scan_fails_on_a_planted_credential(tmp_path):
    planted = tmp_path / "planted.zip"
    with zipfile.ZipFile(planted, "w") as archive:
        archive.writestr("personas.json", json.dumps({
            "personas": {"leak": {"proxy": {"username": "alice", "password": "s3cret"}}}
        }))
    findings = secret_scan.scan_path(planted)
    assert findings
    assert any("username" in message or "credential" in message for _, message in findings)


def test_secret_scan_fails_on_a_planted_proxy_url(tmp_path):
    planted = tmp_path / "url.txt"
    planted.write_text("proxy=socks5://alice:s3cret@10.0.0.1:1080", encoding="utf-8")
    assert secret_scan.scan_path(planted)


def test_secret_scan_catches_mixed_case_and_username_only_forms(tmp_path):
    structured = tmp_path / "mixed.json"
    structured.write_text(json.dumps({
        "proxy": {"Username": "alice", "Password": "s3cret"}
    }), encoding="utf-8")
    assert secret_scan.scan_path(structured)
    url = tmp_path / "username-only.txt"
    url.write_text("proxy=socks5://alice@10.0.0.1:1080", encoding="utf-8")
    assert secret_scan.scan_path(url)
